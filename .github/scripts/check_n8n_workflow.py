"""Check the exported n8n workflow before it is shared on GitHub.

Fails (exit code 1) if the file is broken or still holds private data.
Run from the repository root:
    python .github/scripts/check_n8n_workflow.py
"""
import json
import re
import sys

WORKFLOW = "Assignment_4_Restaurant_AI_Agent/n8n/restaurant_workflow.json"
CHAT_ID_PLACEHOLDER = "=YOUR_CHAT_ID"


def check(workflow: dict, text: str) -> list:
    """Return a list of problems found in the workflow (empty list = all good)."""
    problems = []
    nodes = workflow.get("nodes", [])
    names = {node["name"] for node in nodes}

    # 1. The workflow must have nodes and connections.
    if not nodes or not workflow.get("connections"):
        problems.append("the workflow has no nodes or no connections")

    # 2. The webhook the chatbot calls: POST to /webhook/restaurant.
    webhooks = [n for n in nodes if n["type"].endswith(".webhook")]
    if not any(n["parameters"].get("path") == "restaurant"
               and n["parameters"].get("httpMethod") == "POST" for n in webhooks):
        problems.append("no POST webhook with the path 'restaurant'")

    # 3. Every connection must point to a node that exists.
    for source, outputs in workflow.get("connections", {}).items():
        if source not in names:
            problems.append(f"connection from a missing node: {source}")
        for branch in outputs.get("main", []):
            for link in branch or []:
                if link["node"] not in names:
                    problems.append(f"connection to a missing node: {link['node']}")

    # 4. Telegram chat IDs: an expression from the webhook data, or the placeholder.
    #    A fixed number would be someone's real chat ID.
    for node in nodes:
        if node["type"].endswith(".telegram"):
            chat_id = str(node["parameters"].get("chatId", ""))
            if not (chat_id.startswith("={{") or chat_id == CHAT_ID_PLACEHOLDER):
                problems.append(f"'{node['name']}' has a fixed chat ID")

    # 5. Private data that n8n adds on export.
    if "instanceId" in workflow.get("meta", {}):
        problems.append("meta.instanceId is still in the file")
    if workflow.get("pinData"):
        problems.append("pinData holds saved test data")

    # 6. No email addresses written into the file.
    for email in sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text))):
        problems.append(f"email address in the file: {email}")

    return problems


def main() -> int:
    with open(WORKFLOW, encoding="utf-8") as file:
        text = file.read()
    try:
        workflow = json.loads(text)
    except json.JSONDecodeError as error:
        print(f"FAIL: {WORKFLOW} is not valid JSON: {error}")
        return 1

    problems = check(workflow, text)
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        return 1
    print(f"OK: {WORKFLOW} ({len(workflow['nodes'])} nodes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
