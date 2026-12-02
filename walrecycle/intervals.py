"""独立的整数闭区间集合实现（CC-1 对照口径，不依赖规则引擎）。

区间一律表示为闭区间 [lo, hi]，hi 可为 None 表示 +∞。
"""


class IntervalSet:
    def __init__(self, intervals=None):
        self._intervals = []
        for lo, hi in intervals or []:
            self.add(lo, hi)

    def add(self, lo, hi=None):
        self._intervals.append([lo, hi])
        self._merge()
        return self

    def _merge(self):
        if not self._intervals:
            self._intervals = []
            return
        finite = [item for item in self._intervals if item[1] is not None]
        infinite = [item for item in self._intervals if item[1] is None]
        finite.sort(key=lambda item: item[0])
        merged = []
        for lo, hi in finite:
            if merged and lo <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        if infinite:
            floor = min(item[0] for item in infinite)
            while merged and merged[-1][1] + 1 >= floor:
                floor = min(floor, merged.pop()[0])
            merged.append([floor, None])
        self._intervals = merged

    @property
    def intervals(self):
        return [tuple(item) for item in self._intervals]

    def union(self, other):
        result = IntervalSet(self.intervals)
        for lo, hi in other.intervals:
            result.add(lo, hi)
        return result

    def subtract(self, other):
        """返回 self - other，对 +∞ 区间做有限论域裁剪由调用方保证。"""
        result = []
        for lo, hi in self._intervals:
            pieces = [(lo, hi)]
            for olo, ohi in other._intervals:
                next_pieces = []
                for plo, phi in pieces:
                    # 闭区间相减：无交集
                    if olo > phi or (ohi is not None and ohi < plo):
                        next_pieces.append((plo, phi))
                        continue
                    cut_lo = max(plo, olo)
                    cut_hi = phi if ohi is None else min(phi, ohi)
                    if cut_lo > plo:
                        next_pieces.append((plo, cut_lo - 1))
                    if cut_hi is not None and phi is not None and cut_hi < phi:
                        next_pieces.append((cut_hi + 1, phi))
                    elif cut_hi is None and phi is None:
                        # 无穷区间被 [olo, +∞) 完全吞掉
                        pass
                pieces = next_pieces
            result.extend(pieces)
        return IntervalSet(result)

    def contains(self, value):
        for lo, hi in self._intervals:
            if value >= lo and (hi is None or value <= hi):
                return True
        return False

    def clip(self, universe):
        """把本集合裁剪到有限论域 universe（IntervalSet，必须全部有限）。"""
        result = IntervalSet()
        for lo, hi in self._intervals:
            for ulo, uhi in universe._intervals:
                clo = max(lo, ulo)
                chi = uhi if hi is None else min(hi, uhi)
                if clo <= chi:
                    result.add(clo, chi)
        return result

    def as_segment_flags(self, segments):
        """对段列表返回 {segno: bool}：段闭区间任意 LSN 落入集合即 True。

        回收/保留判定按整段口径：段内存在保留 LSN 即整段保留。
        """
        flags = {}
        for seg in segments:
            hit = False
            for lo, hi in self._intervals:
                hi_eff = seg["end_lsn"] if hi is None else hi
                if lo <= seg["end_lsn"] and hi_eff >= seg["start_lsn"]:
                    hit = True
                    break
            flags[seg["segno"]] = hit
        return flags

    def __eq__(self, other):
        return isinstance(other, IntervalSet) and self.intervals == other.intervals

    def __repr__(self):
        return f"IntervalSet({self.intervals!r})"
