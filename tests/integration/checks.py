import os
import re
from datetime import date

from app.auth import issue_token

MESSAGES = [
    "What's the difference between the Get Clássica and the Get Smart?",
    "What's the weather forecast in Porto Alegre tomorrow?",
    "When will the money from yesterday's sales be deposited?",
    "Do I need a bank account to receive my sales via Pix?",
    "My card machine won't connect to the internet, what should I do?",
    "How does receivables advance (antecipação) work with Getnet?",
    "What's the euro exchange rate today?",
    "My card machine is showing a transaction decline error.",
    "How many installments can I split a sale into with the crediário?",
    "Can I sell through WhatsApp using the Payment Link?",
]


def headers(subject="cliente1988", role="merchant"):
    token = issue_token(subject, role, os.environ["AUTH_PRIVATE_KEY"])
    return {"Authorization": f"Bearer {token}"}


def erase(client, user):
    result = client.post("/admin/erasures", headers=headers("integration", "admin"), json={"user_id": user})
    assert result.status_code == 204
    return result.headers["X-Request-Id"]


def chat(client, message, user="cliente1988", key=None):
    auth = headers(user)
    if key:
        auth["Idempotency-Key"] = key
    response = client.post("/chat", headers=auth, json={"user_id": user, "message": message})
    assert response.status_code == 200
    return response.json()


def read(client, path, role="analyst", params=None):
    response = client.get(path, headers=headers("integration", role), params=params)
    assert response.status_code == 200
    return response.json()


def check_deposit(text: str, deposit: date):
    assert re.search(r"(?<!\d)(?:1,212\.50|1\.212,50)(?!\d)", text)
    month = deposit.strftime("%B")
    name = rf"(?:{month}|{month[:3]}\.?)"
    day = rf"0?{deposit.day}"
    english_day = rf"{day}(?:st|nd|rd|th)?"
    assert re.search(
        rf"\b(?:{name}\s+{english_day}|{english_day}\s+(?:of\s+)?{name}|{day}/0?{deposit.month})\b", text, re.I
    )


def check_decline(text):
    assert re.search(r"\bADQ 4-91\b", text)
