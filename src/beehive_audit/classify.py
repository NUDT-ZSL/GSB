"""逐帧收发状态判决与进入/退出双向滞后。

原始判决采用多线索合取/析取，避免单一能量门限把弱本地声误判为远端泄漏：
- 远端活跃门控（远端分帧 RMS 高于底噪）；
- 近端/远端分帧能量比 nf_ratio_db；
- 自适应残差衰减 res_atten_db（ERLE 式）与残差绝对电平；
- 残差-远端相关度（识别未消净的回声）与延迟状态一致性。

滞后状态机对 DOUBLE 做进入确认（短）与退出保持（长），输出带转移证据的序列。
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import (
    STATE_DOUBLE,
    STATE_FAR_ONLY,
    STATE_NEAR_ONLY,
    STATE_QUIET,
    AuditConfig,
)
from .delay import STATUS_OUT_OF_RANGE


@dataclass
class RawDecision:
    state: str
    cues: list[str]


def classify_raw(features: dict, cfg: AuditConfig) -> RawDecision:
    """根据一帧特征给出原始状态与触发线索（线索会写入结果 CSV 供复核）。"""
    far_rms = float(features["far_rms"])
    near_rms = float(features["near_rms"])
    resid_rms = float(features["resid_rms"])
    nf_ratio_db = float(features["nf_ratio_db"])
    res_atten_db = float(features["res_atten_db"])
    resid_far_corr = float(features["resid_far_corr"])
    delay_status = str(features["delay_status"])

    far_active = far_rms >= cfg.far_rms_floor
    near_active = near_rms >= cfg.near_rms_floor
    local_present = resid_rms >= cfg.resid_local_rms

    cues: list[str] = []
    cues.append(f"far_rms={far_rms:.4f}{'>=' if far_active else '<'}floor{cfg.far_rms_floor}")
    cues.append(f"nf_ratio={nf_ratio_db:+.2f}dB")
    cues.append(f"res_atten={res_atten_db:+.2f}dB")
    cues.append(f"resid_rms={resid_rms:.4f}")
    cues.append(f"resid_far_corr={resid_far_corr:.3f}")
    cues.append(f"delay={delay_status}")

    # 远端静默：只能是近端单讲或安静。
    if not far_active:
        if near_active:
            cues.append("rule:far_silent+near_above_floor=>NEAR_ONLY")
            return RawDecision(STATE_NEAR_ONLY, cues)
        cues.append("rule:both_below_floor=>QUIET")
        return RawDecision(STATE_QUIET, cues)

    # 远端活跃。多线索融合判定“残差是否仍是回声”：
    # - 延迟越界/对齐失效 => 残差必为回声失配，直接按远端处理；
    # - 消回声质量差（ERLE 低于 erle_far_db）时，残差与远端高相关
    #   （过抵消时相关为负，取绝对值）说明残差主要是未消净回声；
    # - 若 ERLE 已高且延迟正常，回声已被充分解释，残差能量即本地活动证据，
    #   短窗相关的符号抖动不再能否决弱本地声，避免单一相关门限漏报。
    poor_cancellation = res_atten_db < cfg.erle_far_db
    residual_echo_dominant = (
        delay_status == STATUS_OUT_OF_RANGE
        or (poor_cancellation and abs(resid_far_corr) >= cfg.resid_corr_high)
        or (res_atten_db < cfg.erle_weak_db and abs(resid_far_corr) > 0.30)
    )
    cues.append(f"fusion:ERLE={'poor' if poor_cancellation else 'good'},"
                f"echo_veto={residual_echo_dominant}")
    strong_local_ratio = nf_ratio_db >= cfg.ratio_local_db and local_present

    if local_present and not residual_echo_dominant:
        cues.append("rule:residual_local_above_floor+echo_not_dominant=>DOUBLE")
        return RawDecision(STATE_DOUBLE, cues)
    if strong_local_ratio and not residual_echo_dominant:
        cues.append("rule:nf_ratio_excess+residual_energy=>DOUBLE")
        return RawDecision(STATE_DOUBLE, cues)

    cues.append("rule:far_active+echo_explains_residual=>FAR_ONLY")
    return RawDecision(STATE_FAR_ONLY, cues)


class DoubleHysteresis:
    """对 DOUBLE 状态做进入/退出双向滞后。

    未确认进入时输出上一确认的非双讲状态（进入滞后）；
    已确认双讲后，连续 exit_confirm 帧非双讲才退出（退出滞后/保持）。
    """

    def __init__(self, cfg: AuditConfig):
        self.cfg = cfg
        self.double_active = False
        self.enter_cnt = 0
        self.exit_cnt = 0
        self.hold_state = STATE_QUIET
        self.last_output = STATE_QUIET

    def update(self, raw_state: str, frame_index: int, evidence: dict) -> tuple[str, dict | None]:
        """返回 (hyst_state, transition 或 None)。"""
        transition = None
        if not self.double_active:
            if raw_state == STATE_DOUBLE:
                self.enter_cnt += 1
                if self.enter_cnt >= self.cfg.enter_confirm_frames:
                    self.double_active = True
                    self.exit_cnt = 0
                    output = STATE_DOUBLE
                    transition = self._transition(self.hold_state, output, frame_index, evidence)
                else:
                    output = self.hold_state
            else:
                self.enter_cnt = 0
                self.hold_state = raw_state
                output = raw_state
        else:
            if raw_state == STATE_DOUBLE:
                self.exit_cnt = 0
                output = STATE_DOUBLE
            else:
                self.exit_cnt += 1
                if self.exit_cnt >= self.cfg.exit_confirm_frames:
                    self.double_active = False
                    self.enter_cnt = 0
                    self.hold_state = raw_state
                    output = raw_state
                    transition = self._transition(STATE_DOUBLE, output, frame_index, evidence)
                else:
                    output = STATE_DOUBLE  # 退出确认期内保持双讲

        if output != self.last_output and transition is None:
            transition = self._transition(self.last_output, output, frame_index, evidence)
        self.last_output = output
        return output, transition

    @staticmethod
    def _transition(src: str, dst: str, frame_index: int, evidence: dict) -> dict:
        return {
            "frame": frame_index,
            "from_state": src,
            "to_state": dst,
            "nf_ratio_db": evidence.get("nf_ratio_db"),
            "res_atten_db": evidence.get("res_atten_db"),
            "resid_far_corr": evidence.get("resid_far_corr"),
            "delay_est": evidence.get("delay_est"),
            "delay_status": evidence.get("delay_status"),
            "cues": evidence.get("cues", ""),
        }
