"""Node for generating customer support responses."""
import logging
from typing import Dict, Any

from src.schemas.agent_state import AgentState
from src.services.llm_service import LLMService

logger = logging.getLogger(__name__)


def generate_response_node(state: AgentState) -> Dict[str, Any]:
    """Generate a response to the customer email.

    Reads: email_subject, email_body, email_classification, retrieved_knowledge
    Updates: generated_response, confidence_score, processing_steps, errors
    Returns: dict with updates only
    """
    llm_service = LLMService()
    llm_service.draft_model = state.get("selected_model")
    llm_service.specialist = state.get("specialist", "general")
    llm_service.preferences = state.get("preferences", "")

    try:
        knowledge_context = state.get("knowledge_context", "")
        # Generate response
        response = llm_service.generate_response(
            subject=state["email_subject"],
            body=(state["email_body"] + "\nPrior approved draft (context only, delivery unknown):\n"
                  + state["previous_draft"] if state.get("previous_draft") else state["email_body"]),
            category=state.get("email_classification") or "general",
            knowledge_context=knowledge_context,
        )

        logger.info("Response generated successfully")

        # Calculate initial confidence score (will be refined in assess_priority)
        confidence_score = 0.8 if knowledge_context else 0.6

        return {
            "generated_response": response,
            "confidence_score": confidence_score,
            "processing_steps": ["generate_response"],
        }

    except Exception as e:
        logger.error(f"Error generating response: {str(e)}")
        return {
            "generated_response": "Unable to generate response at this time. Please contact support.",
            "confidence_score": 0.3,
            "processing_steps": ["generate_response"],
            "errors": [f"Response generation error: {str(e)}"],
        }
