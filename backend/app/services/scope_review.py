"""Bounded review hints. Preserve original offsets for human verification."""
import re

TOPICS = {
    "identity": (r"\b(login|authentication|identity|sign.in)\b", "Which roles, sign-in methods and permissions are required?"),
    "payments": (r"\b(payments?|checkout|billing)\b", "Which providers, currencies and refunds are in scope?"),
    "offline": (r"\boffline\b", "How should offline changes and sync conflicts be resolved?"),
    "integrations": (r"\b(api|integrations?|webhook)\b", "Which systems, data volumes and API limits apply?"),
    "availability": (r"\b(availability|uptime|sla)\b", "What uptime and recovery targets apply?"),
}
QUALITY = re.compile(r"\b(uptime|availability|latency|performance|encryption|accessibility|concurrent|response time)\b", re.I)
VAGUE = re.compile(r"\b(fast|simple|intuitive|scalable|seamless|etc|as needed|user.friendly)\b", re.I)
REQUIREMENT = re.compile(r"\b(shall|must|should|needs? to|as an?)\b", re.I)
NEGATION = re.compile(r"\b(?:shall|must|should) not\b")


def review_scope(text: str, fields: dict) -> dict:
    evidence = {}
    for name, field in fields.items():
        if not isinstance(field, dict):
            continue
        spans = []
        for snippet in field.get("evidence", [])[:3]:
            start = text.find(snippet)
            if snippet and start >= 0:
                spans.append({"start": start, "end": start + len(snippet), "text": snippet})
        evidence[name] = {"strategy": field.get("strategy", "derived"), "spans": spans}

    seen: dict[str, tuple[int, bool]] = {}
    items: list[dict] = []
    for match in re.finditer(r"[^\r\n.!?]+", text):
        raw = match.group()[:500]
        if not (REQUIREMENT.search(raw) or QUALITY.search(raw)):
            continue
        key = " ".join(raw.casefold().split())
        negative = bool(NEGATION.search(key))
        key = NEGATION.sub("must", key)
        key = re.sub(r"\b(?:shall|should)\b", "must", key)
        flags = []
        if key in seen:
            first, prior_negative = seen[key]
            flags.append("duplicate" if prior_negative == negative else "possible_conflict")
        else:
            first = len(items)
            seen[key] = (first, negative)
        if VAGUE.search(raw):
            flags.append("ambiguous")
        items.append({"start": match.start(), "end": match.start() + len(raw), "text": raw,
                      "kind": "quality" if QUALITY.search(raw) else "functional",
                      "flags": flags, "related_index": first if first != len(items) else None})
        if len(items) == 200:
            break
    questions = [{"topic": key, "mentioned": bool(re.search(pattern, text, re.I)), "question": question}
                 for key, (pattern, question) in TOPICS.items()]
    return {"evidence": evidence, "requirements": items, "questions": questions,
            "limit_reached": len(items) == 200,
            "needs_review": (fields.get("size_fp") or {}).get("coverage_flag") != "ok"
            or len(items) == 200 or any(item["flags"] for item in items)}
