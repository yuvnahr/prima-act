"""Public policies shared by live serving and offline replay."""
from json import JSONDecodeError

from ..wire import digest, encode, read_json, require
from .retrieval import FIXED

GENERATION = ("eager", "one", "lazy", "targeted")
REUSE_POLICIES = {"independent-v2", "reader-only-v2", "retrieval-only-v2"}
ALTERNATE = "\nLook for an alternative that is directly supported by the cited text."
REPAIR = {
    "invalid_json": "Return one complete JSON object using the requested fields.",
    "invalid_schema": "Use the requested field names and data types.",
    "duplicate_labels": "List each evidence label at most once.",
    "nonexistent_labels": "Use only evidence labels present in the prompt.",
    "missing_claims": "Include factual claims that directly support the answer.",
    "missing_citations": "Cite the evidence for each claim using its label.",
    "attribution": "State the answer explicitly in a claim supported by the cited text.",
    "entailment": "Remove unsupported claims and cite text that entails the remaining answer.",
}


def policy(arm):
    if "serving_v2" not in arm:
        return None
    value = arm["serving_v2"]
    fields = {"generation", "efficient", "min_reader_ns", "strict_reuse"}
    require(isinstance(value, dict) and fields <= value.keys() <= fields | {"early_exit", "journal_reader", "reuse_policy"}
            and value["generation"] in GENERATION and type(value["efficient"]) is bool
            and type(value["min_reader_ns"]) is int and value["min_reader_ns"] >= 0
            and type(value["strict_reuse"]) is bool and type(value.get("early_exit", False)) is bool
            and type(value.get("journal_reader", False)) is bool
            and not arm.get("confirmation_control"),
            "invalid development v2 serving policy")
    require(not value["strict_reuse"] or (arm.get("scoring_profile") and arm["strict"] and arm["retry"]
                                        and not arm.get("certificate_mode")),
            "reuse requires canonical strict retries")
    if "reuse_policy" in value:
        require(value["reuse_policy"] in REUSE_POLICIES and value["strict_reuse"]
                and value.get("early_exit") and value.get("journal_reader"),
                "versioned reuse requires strict retries, early sampling and dispatch journaling")
    return value


def parse_reason(reply, selected):
    text = reply["text"].strip()
    try:
        value = read_json(text)
    except (TypeError, ValueError) as exc:
        incomplete = isinstance(exc, JSONDecodeError) and (exc.pos == len(text) or
                                                            exc.msg.startswith("Unterminated string"))
        return "invalid_json", incomplete
    if not (isinstance(value, dict) and value.keys() == {"answer", "claims", "citations"}
            and isinstance(value["answer"], str) and value["answer"].strip()
            and all(isinstance(value[key], list) and all(isinstance(v, str) and v.strip() for v in value[key])
                    for key in ("claims", "citations"))):
        return "invalid_schema", False
    labels = value["citations"]
    if len(set(labels)) != len(labels):
        return "duplicate_labels", False
    if any(label not in selected for label in labels):
        return "nonexistent_labels", False
    if value["answer"].strip() == "UNKNOWN":
        return ("unknown" if not value["claims"] and not labels else "invalid_schema"), False
    if not value["claims"]:
        return "missing_claims", False
    return ("eligible" if labels else "missing_citations"), False


def diagnosis(reply, selected, budget):
    reason, incomplete = parse_reason(reply, selected)
    limit = reply["output_tokens"] == budget
    return dict(parse=reason, output_limit_reached=limit,
                truncation_evidence=incomplete and limit and reply.get("stop") != "eos")


def repair_reason(diagnostic, observations):
    reason = diagnostic["parse"]
    if reason != "eligible":
        return reason
    for observation in observations:
        if not observation["passed"]:
            if observation["obligation"] == "joint_entailment":
                return observation.get("failure", "entailment")
            return "immutable_rejection"
    return "immutable_rejection"


def alternate_prompt(prompt, mode, reason):
    return prompt + (("\n" + REPAIR[reason]) if mode == "targeted" else ALTERNATE)


def can_reserve_alternate(remaining, incumbent, diagnostics, finals):
    # The second wire is not known until generation. This is a lower bound.
    parent = encode(incumbent).decode()
    placeholder = ""
    action = dict(name="reader-1", target=0, source=placeholder)
    application = len(encode(dict(proposal=action, source=parent))) + len(encode(placeholder))
    request = lambda tests: len(encode(dict(source=placeholder, tests=tests)))
    q, f = len(diagnostics), len(finals)
    diagnostic = request(diagnostics) + max(64, 8 * q)
    final = request(diagnostics) + 1 + 5 * q + request(finals) + 1 + 6 * f
    return (remaining["applications"] >= 1 and remaining["verifications"] >= 2
            and remaining["work"] >= 4 + q + f and remaining["primitives"] >= q + f
            and remaining["bytes"] >= application + max(64, diagnostic, final))


def retrieval_binding(demand, records, arm, model, pool, scores):
    if demand.get("archive") or demand.get("as_of") or not model or len(pool) != 100:
        return None
    depth = FIXED.get(arm["retrieval"], 100)
    if len(set(scores[:min(100, depth + 1)])) != min(100, depth + 1):
        return None
    return digest(encode(dict(question=demand["question"], policy=arm, model=model, depth=depth,
                              ordered=[[key, score, records[tuple(key)]]
                                       for key, score in zip(pool[:depth], scores[:depth], strict=True)])))


def reader_binding(prompt, output_cap, input_tokens, packed_records, model):
    return digest(encode(dict(prompt=prompt, output_cap=output_cap, input_tokens=input_tokens,
                              packed_records=packed_records, model=model, decoding="pinned-greedy-v1")))


def exact_reader_binding(demand, prompt, output_cap, tokens, token_ids, packed_records, model, position, repair):
    require(type(tokens) is int and type(token_ids) is list and len(token_ids) == tokens
            and all(type(token) is int and token >= 0 for token in token_ids), "invalid retained reader token IDs")
    require(model and not demand.get("archive") and not demand.get("as_of"), "exact reader binding requires current evidence")
    return digest(encode(dict(version=2, demand=demand["id"], question=demand["question"], prompt=prompt,
                              output_cap=output_cap, token_ids=token_ids, packed_records=packed_records, model=model,
                              position=position, repair=repair, decoding="pinned-greedy-all-one-mask-v1")))


def retrieval_disposition(binding, previous):
    if not previous:
        return "initial_attempt"
    if not binding:
        return "unavailable_dependencies"
    if binding != previous.get("reuse_inputs"):
        return "changed_dependencies"
    if previous["retrieval"]["incomplete"]:
        return "incomplete_source"
    return "hit"


def reused_reply(previous, position, binding):
    replies = previous.get("reader", ()) if previous else ()
    if position >= len(replies) or replies[position].get("binding") != binding:
        return None
    reply = replies[position]
    return {key: reply[key] for key in ("text", "prompt", "input_tokens", "output_tokens", "binding", "stop")
            if key in reply} | dict(reused_sha256=digest(encode(reply)))


def exact_reply(previous, position, binding):
    if previous is None:
        return None, "initial_attempt"
    replies = previous.get("reader", ())
    if position >= len(replies):
        return None, "source_call_absent"
    if replies[position].get("stop") not in {"eos", "token_limit"}:
        return None, "source_call_incomplete"
    reply = reused_reply(previous, position, binding)
    return (reply, "hit") if reply else (None, "changed_dependencies")
