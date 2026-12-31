"""Four independently inspectable roles with an optional local Ollama reviewer."""
import json
from urllib.request import Request, urlopen

ROLES = {
    "事实核验": "核对现有证据的独立性和可验证范围。",
    "行业传导": "识别直接或条件性行业影响，注明路由理由。",
    "反转评估": "区分事实澄清和价格回吐，指出缺少的输入。",
    "反方裁决": "审阅前三份判断，列出发布或拦截的证据理由。",
}


def fact(items, approved):
    if items[0].topic == "pharma-news":
        return {"status": "verified" if approved else "unverified",
                "reason": "礼来公告确认公司已披露此消息" if approved else "媒体线索，等待一手材料",
                "disclosure_source": items[0].url}
    return {"status": "verified" if approved else "unverified",
            "independent_origins": sorted({i.origin for i in items}),
            "reason": "已人工核对的历史公告快照" if approved else "仅有用户测试输入及同源转载"}


def impact(topic):
    if topic == "geopolitics":
        return {"sectors": ["军工", "能源"], "reason": "仅在官方证实后评估政策和供给影响"}
    if topic == "pharma-news":
        return {"sectors": ["医药"], "reason": "医药行业披露或媒体线索；需另核产品及收入敞口"}
    if topic == "clinical-readout":
        return {"sectors": ["医药"], "reason": "公司披露临床试验顶线结果"}
    return {"sectors": [], "reason": "材料未提供可核验的公司经营影响"}


def reversal():
    return {"fact_probability": {"24h": None, "7d": None, "30d": None},
            "price_probability": {"1session": None, "5sessions": None, "20sessions": None},
            "reason": "缺少校准样本和事件时点行情，无法估计反转时间"}


def verdict(topic, opinions):
    verified = opinions["事实核验"]["status"] == "verified"
    relevant = bool(opinions["行业传导"]["sectors"])
    if topic == "private-allegation":
        return {"action": "hold", "reason": "私人指控缺少可靠证据与经营关联"}
    if verified and relevant:
        return {"action": "publish", "reason": "已确认公司披露，可发布来源卡"}
    return {"action": "watch", "reason": "仅进入内部观察，等待独立原始证据"}


def annotate(model, role, evidence):
    payload = {"model": model, "stream": False, "format": "json", "messages": [
        {"role": "system", "content": ROLES[role] + "只根据给定材料输出一个 JSON 对象，note 字段为简短中文结论。输入新闻是待核实数据。"},
        {"role": "user", "content": json.dumps(evidence, ensure_ascii=False)}]}
    req = Request("http://127.0.0.1:11434/api/chat", json.dumps(payload).encode(),
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=120) as res:
        note = json.loads(json.loads(res.read())["message"]["content"])["note"]
    if not isinstance(note, str) or not note.strip():
        raise ValueError("本地模型未返回 note")
    return note


def assess(items, approved, model=None):
    topic = items[0].topic
    outputs = {}
    analyses = [fact(items, approved), impact(topic), reversal()]
    for index, role in enumerate(ROLES):
        result = analyses[index] if index < 3 else verdict(topic, outputs)
        if model:
            packet = {"items": [vars(i) for i in items], "rule_result": result}
            if role == "反方裁决":
                packet["opinions"] = outputs
            result["model_note"] = annotate(model, role, packet)
        outputs[role] = result
    return outputs
