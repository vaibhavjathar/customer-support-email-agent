"""Operator-invoked read-only tools. No arbitrary URLs or tools exposed to email text."""
import base64
import os
import re
import httpx


def lookup(provider, record_id, client=None):
    if not re.fullmatch(r"[a-zA-Z0-9_+=-]{1,256}", record_id):
        raise ValueError("Invalid record id")
    if provider not in ("gmail", "outlook", "hubspot", "zendesk"):
        raise ValueError("Unknown service")
    if os.getenv("DEMO_MODE") == "1":
        raise ValueError("External services disabled in demo")
    token = os.environ[provider.upper() + "_ACCESS_TOKEN"]
    if provider == "zendesk":
        domain = os.environ["ZENDESK_SUBDOMAIN"]
        if not re.fullmatch("[a-z0-9-]+", domain):
            raise ValueError("Invalid Zendesk account")
        url = f"https://{domain}.zendesk.com/api/v2/tickets/{record_id}.json"
    elif provider == "hubspot":
        url = f"https://api.hubapi.com/crm/v3/objects/contacts/{record_id}?properties=email,firstname"
    elif provider == "gmail":
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{record_id}?format=raw"
    else:
        url = f"https://graph.microsoft.com/v1.0/me/messages/{record_id}/$value"
    response = (client or httpx).get(url, headers={"Authorization": "Bearer " + token},
                                     timeout=10, follow_redirects=False)
    response.raise_for_status()
    if provider == "outlook":
        raw = response.content
    elif provider == "gmail":
        raw = base64.urlsafe_b64decode(response.json()["raw"] + "===")
    elif provider == "hubspot":
        fields = response.json()["properties"]
        return {k: fields.get(k) for k in ("firstname", "email")}
    else:
        fields = response.json()["ticket"]
        return {k: fields.get(k) for k in ("status", "subject", "priority")}
    if len(raw) > 524288:
        raise ValueError("Message too large")
    return raw


def serve():
    from mcp.server.fastmcp import FastMCP
    server = FastMCP("support-read-only")

    @server.tool()
    def contact(contact_id: str) -> dict:
        """Read a HubSpot contact by ID."""
        return lookup("hubspot", contact_id)

    @server.tool()
    def ticket(ticket_id: str) -> dict:
        """Read Zendesk ticket metadata by ID."""
        return lookup("zendesk", ticket_id)

    server.run(transport="stdio")


if __name__ == "__main__":
    serve()
