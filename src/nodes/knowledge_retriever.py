"""Node for knowledge base retrieval."""
import logging
from functools import lru_cache
from typing import Dict, Any

from src.schemas.agent_state import AgentState
from src.services.llm_service import LLMService
from src.services.knowledge_service import KnowledgeService

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def knowledge_index():
    return KnowledgeService()


def retrieve_knowledge_node(state: AgentState) -> Dict[str, Any]:
    """Retrieve relevant knowledge base articles using FAISS RAG.

    Reads state via bracket notation:
    - email_subject: email subject line
    - email_body: email body content
    - email_classification: email category

    Updates state with:
    - retrieved_knowledge: list of relevant document titles
    - processing_steps: workflow step tracking
    - conversation_history: step metadata
    - errors: any errors encountered

    Returns: dict with updates only (no state mutation)
    """
    llm_service = LLMService()
    knowledge_service = knowledge_index()

    try:
        # Generate knowledge queries based on email using LLM
        queries = llm_service.retrieve_knowledge_queries(
            subject=state["email_subject"],
            body=state["email_body"],
            category=state.get("email_classification") or "general",
        )

        logger.info(f"Generated {len(queries)} knowledge queries for RAG search")

        category = state.get("email_classification")
        if category == "refund":
            category = "billing"
        text = (state["email_subject"] + " " + state["email_body"]).lower()
        if category == "technical" and "api" not in text and any(
            term in text for term in ("password", "login", "sign in", "sign-in")
        ):
            category = "account"
            queries = ["password reset" if "password" in text else "account login", *queries]
        articles = knowledge_service.hybrid_search(queries, category)
        retrieved_titles = [article["title"] for article in articles]
        return {
            "retrieved_knowledge": retrieved_titles,
            "knowledge_context": knowledge_service.format_knowledge_context(articles),
            "source_ids": [str(article["id"]) for article in articles],
            "processing_steps": ["retrieve_knowledge"],
            "conversation_history": [{
                "step": "knowledge_retrieval",
                "queries": queries,
                "articles_found": len(retrieved_titles),
                "faiss_rag": knowledge_service.use_faiss,
            }],
        }

    except Exception as e:
        logger.error(f"Error retrieving knowledge: {str(e)}")
        return {
            "retrieved_knowledge": [],
            "processing_steps": ["retrieve_knowledge"],
            "errors": [f"Knowledge retrieval error: {str(e)}"],
        }
