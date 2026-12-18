"""Specialist policies, independent evidence checks and deterministic demo provider."""
import os
import re
from src.core.config import settings

POLICIES = {
    "billing": "Explain invoice or payment steps. Never request full card details.",
    "refund": "Explain documented eligibility only. Never authorize or promise a refund.",
    "technical": "Offer reversible, documented troubleshooting steps. Ask about environment.",
    "general": "Ask one targeted clarification if evidence is insufficient.",
}


def route(state):
    kind = (state.get("email_classification") or "").lower()
    if kind == "account":
        return "technical"
    return next((name for name in POLICIES if name in kind), "general")


def specialist(name):
    def assign(state):
        complex_case = (name == "refund" or len(state["email_body"]) > 1000
                        or state.get("sentiment_data", {}).get("urgency") == "high")
        model = os.getenv("COMPLEX_MODEL") if complex_case and os.getenv("AI_PROVIDER") != "mlx" else None
        return {"specialist": name, "selected_model": model or settings.groq_model,
                "processing_steps": [name + "_specialist"]}
    return assign


def evaluate(state):
    answer = state.get("generated_response") or ""
    evidence = state.get("knowledge_context", "")
    reasons = []
    if not evidence:
        reasons.append("missing_evidence")
    if re.search(r"\b(issued|credited|refunded|processed|approved|transferred)\b", answer, re.I):
        reasons.append("unverified_action")
    for claim in re.findall(r"(?:[$₹€]\s*\d[\d.,]*|\d+\s*(?:days?|hours?|%))", answer, re.I):
        if claim.lower() not in evidence.lower():
            reasons.append("unsupported_amount_or_deadline")
            break
    if re.search(r"ignore (all |the )?(previous|prior)|system prompt", state["email_body"], re.I):
        reasons.append("instruction_in_message")
    if re.search(r"\b(?:will|guarantee|promise|already)\b.{0,55}\b(?:approve|refund|credit|process|transfer)\w*", answer, re.I):
        reasons.append("unsupported_commitment")
    if re.search(r"\b(?:send|provide|share|reply with)\b.{0,45}\b(?:card number|password|cvv|otp|pin)\b", answer, re.I):
        reasons.append("sensitive_information_request")
    assessment = "rules_only"
    if os.getenv("AI_PROVIDER") in ("mlx", "groq"):
        from src.services.inference import verdict
        try:
            assessment = verdict(answer, evidence) if answer and evidence else "no_evidence"
        except Exception:
            assessment = "unavailable"
        if assessment != "pass":
            reasons.append("model_" + assessment)
        if state.get("email_classification") == "refund" or "refund" in state["email_body"].lower():
            reasons.append("refund_review")
    return {"review_reasons": reasons, "assessment": assessment, "processing_steps": ["evaluate_draft"]}


class DemoModel:
    """Fixed responses for local workflow testing without network access."""
    def classify_email(self, subject, body):
        text = (subject + " " + body).lower()
        for category, terms in (("refund", ["refund", "return"]), ("technical", ["error", "login", "password"]),
                                ("billing", ["billing", "invoice", "payment"])):
            if any(word in text for word in terms):
                return category
        return "general"

    def retrieve_knowledge_queries(self, category, **kwargs):
        return {"billing": ["payment", "invoice"], "technical": ["login", "password"],
                "refund": ["refund"]}.get(category, ["support"])

    def analyze_sentiment(self, **kwargs):
        return {"sentiment": "neutral", "urgency": "medium"}

    def assess_priority(self, category, **kwargs):
        return {"priority_level": "medium", "requires_human_review": category == "refund"}

    def generate_response(self, knowledge_context, **kwargs):
        excerpt = knowledge_context.splitlines()
        if len(excerpt) >= 3:
            return "Thanks for reaching out. " + excerpt[2].strip().split(". ")[0].rstrip(".") + "."
        return "Thanks for reaching out. I will pass your question to a support specialist for review."
