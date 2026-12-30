"""Ready-made workflow templates."""


def _node(node_id, kind, name, x, y, next=None, **config):
    node = {"id": node_id, "type": kind, "name": name, "config": config, "x": x, "y": y}
    if next:
        node["next"] = next
    return node


def _base() -> list[dict]:
    condition = _node("urgent", "condition", "Is it urgent?", 320, 40,
                      left="{{steps.triage.priority}}", op="equals", right="high")
    condition.update(on_true="alert", on_false="note")
    return [
        {"id": "email_triage", "name": "Email triage", "description": "Analyze an email and create a follow-up task for urgent ones.",
         "definition": {"start": "triage", "nodes": [
             _node("triage", "analyze_email", "Read the email", 40, 40, "urgent", text="{{input.text}}"), condition,
             _node("alert", "create_task", "Create urgent task", 600, 0, title="Urgent email",
                   description="{{steps.triage.summary}}", priority="high"),
             _node("note", "template", "File a note", 600, 170, value="Routine: {{steps.triage.summary}}")]}},
        {"id": "digest", "name": "Summarize and email", "description": "Summarize text, then email it after approval.",
         "definition": {"start": "summary", "nodes": [
             _node("summary", "summarize", "Summarize", 40, 80, "mail", text="{{input.text}}"),
             _node("mail", "send_email", "Send digest", 320, 80, to="{{input.email}}", subject="Your summary",
                   body="{{steps.summary.text}}")]}},
        {"id": "lead", "name": "Lead extractor", "description": "Pull contact details out of a message and classify it.",
         "definition": {"start": "fields", "nodes": [
             _node("fields", "extract", "Extract contact", 40, 80, "kind", text="{{input.text}}", fields="name, email, company, budget"),
             _node("kind", "classify", "Classify lead", 320, 80, text="{{input.text}}", labels="hot, warm, cold")]}},
        {"id": "routing", "name": "Keyword router", "description": "Branching logic that runs without the AI model.",
         "definition": {"start": "check", "nodes": [
             {**_node("check", "condition", "Mentions refund?", 40, 80, left="{{input.text}}", op="contains", right="refund"),
              "on_true": "yes", "on_false": "no"},
             _node("yes", "template", "Billing queue", 320, 0, value="Route to billing: {{input.text}}"),
             _node("no", "template", "General queue", 320, 170, value="Route to general: {{input.text}}")]}},
    ]


CATEGORIES = {"email_triage": "Support", "digest": "Productivity", "lead": "Sales", "routing": "Support"}


def _chain(key, name, category, description, *steps) -> dict:
    """A straight-line template: each step is (id, type, title, config)."""
    nodes = [_node(sid, kind, title, 40 + 270 * i, 80, steps[i + 1][0] if i + 1 < len(steps) else None, **config)
             for i, (sid, kind, title, config) in enumerate(steps)]
    return {"id": key, "name": name, "category": category, "description": description,
            "definition": {"start": steps[0][0], "nodes": nodes}}


def templates() -> list[dict]:
    items = [{**t, "category": CATEGORIES[t["id"]]} for t in _base()]
    items += [
        _chain("ticket_reply", "Ticket reply drafter", "Support", "Summarize a ticket and write a reply draft.",
               ("sum", "summarize", "Summarize ticket", {"text": "{{input.text}}"}),
               ("draft", "prompt", "Draft reply", {"instruction": "Write a short, polite support reply.", "text": "{{steps.sum.text}}"})),
        _chain("ticket_task", "Ticket follow-up task", "Support", "Create a follow-up task from a request. No AI key needed.",
               ("task", "create_task", "Create task", {"title": "Follow up", "description": "{{input.text}}", "priority": "high"})),
        _chain("lead_email", "Lead welcome email", "Sales", "Draft a welcome email and send it after approval.",
               ("draft", "prompt", "Write welcome", {"instruction": "Write a brief welcome email.", "text": "{{input.text}}"}),
               ("send", "send_email", "Send welcome", {"to": "{{input.email}}", "subject": "Welcome", "body": "{{steps.draft.text}}"})),
        _chain("meeting_notes", "Meeting notes to task", "Productivity", "Pull action items out of notes and save a task.",
               ("items", "prompt", "Find action items", {"instruction": "List the action items.", "text": "{{input.text}}"}),
               ("task", "create_task", "Save task", {"title": "Meeting actions", "description": "{{steps.items.text}}"})),
        _chain("news_brief", "Content brief to Slack", "Marketing", "Summarize content and post it after approval.",
               ("sum", "summarize", "Summarize", {"text": "{{input.text}}"}),
               ("post", "slack_message", "Post to Slack", {"text": "{{steps.sum.text}}"})),
        _chain("feedback", "Feedback sentiment tagger", "Marketing", "Label customer feedback by sentiment.",
               ("tag", "classify", "Tag sentiment", {"text": "{{input.text}}", "labels": "positive, neutral, negative"})),
        _chain("invoice", "Invoice data extractor", "Finance", "Extract vendor, total and due date from invoice text.",
               ("fields", "extract", "Extract invoice", {"text": "{{input.text}}", "fields": "vendor, invoice_number, total, due_date"})),
        _chain("api_check", "API health check", "Operations", "Call a public API and record the reply. No AI key needed.",
               ("call", "http_request", "Call the API", {"method": "GET", "url": "https://api.github.com/zen"}),
               ("note", "template", "Record it", {"value": "API said: {{steps.call.body}}"})),
        _chain("delayed_reminder", "Delayed reminder task", "Operations", "Wait, then create a reminder task. No AI key needed.",
               ("wait", "delay", "Wait a minute", {"seconds": "60"}),
               ("task", "create_task", "Remind me", {"title": "Reminder", "description": "{{input.text}}"})),
    ]
    needs = {"ai": "AI model key", "send_email": "SMTP email", "slack_message": "Slack webhook"}
    ai = {"summarize", "prompt", "classify", "extract", "analyze_email", "agent"}
    for t in items:
        kinds = {n["type"] for n in t["definition"]["nodes"]}
        t["requires"] = sorted({needs["ai" if k in ai else k] for k in kinds if k in ai or k in needs})
    return items
