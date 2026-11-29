"""聚合诊断：按主题与订阅方统计校验通过率、拒绝次数、
不兼容读取次数，并形成版本谱系诊断视图。
"""


class Diagnostics:
    def __init__(self):
        # (topic, subscriber) -> 计数器
        self._read_stats = {}
        # topic -> 校验计数
        self._validate_stats = {}
        # topic -> [触发拒绝的消息键]
        self._rejected_keys = {}
        # 隔离区：非法消息及其拒绝码
        self.quarantine = []

    def _read_counter(self, topic, subscriber):
        return self._read_stats.setdefault((topic, subscriber), {
            "validated": 0, "adapted": 0, "incompatible_reads": 0,
        })

    def record_validated(self, message):
        stat = self._validate_stats.setdefault(
            message.topic, {"passed": 0, "rejected": 0})
        stat["passed"] += 1

    def record_rejected(self, topic, msg_key, rejections):
        stat = self._validate_stats.setdefault(
            topic, {"passed": 0, "rejected": 0})
        stat["rejected"] += 1
        self._rejected_keys.setdefault(topic, [])
        if msg_key not in self._rejected_keys[topic]:
            self._rejected_keys[topic].append(msg_key)
        self.quarantine.append({
            "topic": topic, "key": msg_key,
            "codes": [r.render() for r in rejections],
        })

    def record_read(self, topic, subscriber, message, ok):
        stat = self._read_counter(topic, subscriber)
        stat["validated"] += 1
        if ok:
            stat["adapted"] += 1
        else:
            stat["incompatible_reads"] += 1

    def render_topic_summary(self, topic):
        stat = self._validate_stats.get(topic, {"passed": 0, "rejected": 0})
        total = stat["passed"] + stat["rejected"]
        rate = (stat["passed"] / total * 100.0) if total else 0.0
        keys = self._rejected_keys.get(topic, [])
        return ("topic=%s 校验通过 %d/%d (%.1f%%) 拒绝 %d 次 拒绝消息键=%s" % (
            topic, stat["passed"], total, rate, stat["rejected"],
            keys if keys else "无"))

    def render_subscriber_summary(self):
        lines = []
        for (topic, subscriber), stat in sorted(self._read_stats.items()):
            total = stat["validated"]
            rate = (stat["adapted"] / total * 100.0) if total else 0.0
            lines.append(
                "subscriber=%s topic=%s 适配通过 %d/%d (%.1f%%) "
                "不兼容读取 %d 次" % (
                    subscriber, topic, stat["adapted"], total, rate,
                    stat["incompatible_reads"]))
        return lines

    def render_lineage(self, registry, topic):
        """版本谱系诊断视图：提交顺序、兼容裁决、拒绝消息键。"""
        lines = ["lineage topic=%s" % topic]
        for record in registry.lineage(topic):
            head = "  #%d v%d -> %s" % (
                record["order"], record["version"], record["verdict"])
            if record["version"] in registry.effective_versions(topic):
                head += "（生效）"
            else:
                head += "（被拒，不进入生效序列）"
            lines.append(head)
            for item in record["breaking"]:
                lines.append("    %s %s %s" % (
                    item["code"], item["path"], item["reason"]))
        keys = self._rejected_keys.get(topic, [])
        lines.append("  触发拒绝的消息键: %s" % (keys if keys else "无"))
        return "\n".join(lines)
