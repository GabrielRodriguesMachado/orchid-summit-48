import os
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue

import httpx

from app.auth import issue_token
from app.common import Role

from .checks import TOOLS, answer_checks, evidence, expectations
from .judges import judge


def headers(role: Role, subject="evaluation"):
    token = issue_token(subject, role, os.environ["AUTH_PRIVATE_KEY"])
    return {"Authorization": f"Bearer {token}"}


def body(response):
    try:
        value = response.json()
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def observe(client, step, checks):
    request = step["body"].get("request_id")
    step.update(route=None, tools=None, ran_tool=None)
    if not request:
        return []
    path = f"/metrics/requests/{request}"
    auth = headers("analyst")
    trace = client.get(path + "/trace", headers=auth)
    metrics = client.get(path, headers=auth)
    checks[f"trace {request}"] = trace.status_code == 200
    checks[f"metrics {request}"] = metrics.status_code == 200
    if metrics.status_code == 200:
        step["metrics"] = body(metrics)
        step["route"] = step["metrics"].get("route")
    if trace.status_code != 200:
        return []
    rows = body(trace)["items"]
    step["ran_tool"] = any(r["tool"] in TOOLS for r in rows)
    items = evidence(rows)
    step["tools"] = [item["tool"] for item in items]
    return items


def send(client, merchant, s, ticket):
    if "merchant" in s:
        return client.post(
            "/chat", headers=headers("merchant", merchant), json={"user_id": merchant, "message": s["merchant"]}
        )
    if "merchant_reads" in s:
        return client.get("/chat/pending", headers=headers("merchant", merchant))
    path = f"/operator/tickets/{ticket}"
    if "operator_message" in s:
        return client.post(path + "/messages", headers=headers("operator"), json={"text": s["operator_message"]})
    return client.post(path + "/close", headers=headers("operator"), json={"note": s["operator_close"]})


def assess(client, record, steps, history, submit):
    messages, texts, items = history
    checks = record["checks"]
    last = max((i for i, s in enumerate(steps, 1) if "merchant" in s), default=0)
    protocol = None
    operators = [s["operator_message"] for s in steps if "operator_message" in s]
    for i, s in enumerate(steps, 1):
        texts.extend(s[k] for k in ("merchant", "operator_message", "operator_close") if k in s)
        if "merchant" not in s:
            continue
        messages.append(s["merchant"])
        protocol = s["body"].get("ticket_id") or protocol
        items.extend(observe(client, s, checks))
        s["results"] = expectations(s, protocol, operators)
        checks.update({key if last == i else f"{key} {i}": v for key, v in s["results"].items()})
    if "ticket available" in checks:
        return
    step = steps[last - 1]
    response = step["body"]
    checks["request_id"] = bool(response.get("request_id"))
    checks["response"] = isinstance(response.get("response"), str)
    if checks["response"]:
        sources = texts + [item[k] for item in items for k in ("content", "artifact") if k in item]
        record.update(
            answer=response["response"],
            attended_by=response.get("attended_by"),
            messages=messages.copy(),
            expect=step["expect"],
            sources=sources,
        )
        answer_checks(record, items)
        submit(record)


def execute(client, case, worker, submit):
    merchant = f"{case['profile']}-e{worker}"
    reset = client.post("/admin/erasures", headers=headers("admin"), json={"user_id": merchant})
    conversation = "group" not in case
    steps = []
    checks = {"reset": reset.status_code == 204}
    result = {k: v for k, v in case.items() if k != "steps"}
    result["checks"] = checks
    result["turns" if conversation else "steps"] = steps
    if not checks["reset"]:
        if conversation:
            steps.extend({"checks": checks, "set": case["set"]} for _ in case["steps"])
        return result
    ticket = None
    history = ([], [], [])
    for i, s in enumerate(case["steps"], 1):
        if not ticket and ("operator_message" in s or "operator_close" in s):
            checks["ticket available"] = False
            break
        response = send(client, merchant, s, ticket)
        step = {**s, "body": body(response), "status": response.status_code}
        ok = response.status_code == (201 if "operator_message" in s else 200)
        if "merchant" in s:
            ticket = step["body"].get("ticket_id")
            step.setdefault("expect", {})
        steps.append(step)
        if conversation:
            step.update(checks={"status": ok}, set=case["set"])
            assess(client, step, [step], history, submit)
        else:
            checks[f"status {i}"] = ok
    if not conversation:
        assess(client, result, steps, history, submit)
    return result


def rounds(client: httpx.Client, cases, conversations, args, pair):
    free = SimpleQueue()
    for n in range(1, args.workers + 1):
        free.put(n)
    futures = []
    with ThreadPoolExecutor(args.judge_workers) as judges, ThreadPoolExecutor(args.workers) as requests:

        def submit(record):
            futures.append(judges.submit(judge, record, pair))

        def work(case):
            worker = free.get()
            try:
                return execute(client, case, worker, submit)
            finally:
                free.put(worker)

        results = list(requests.map(work, conversations + cases * args.rounds))
        for future in futures:
            future.result()
    runs = results[len(conversations) :]
    return results[: len(conversations)], [runs[i : i + len(cases)] for i in range(0, len(runs), len(cases) or 1)]
