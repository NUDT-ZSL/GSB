import "../styles/app.css";
import "../styles/media.css";

/**
 * 事故批次候选 D：媒体页“整体收紧”后的过紧构建。
 * 沙盒 sandbox="allow-scripts"（无 allow-same-origin）下，
 * 播放器启动即读取 localStorage 保存的音量/片段偏好，
 * Chromium 对 opaque origin 文档的 localStorage 访问抛 SecurityError，
 * bundle 初始化中断，播放/暂停与片段切换按钮无响应。
 */

const preferences = JSON.parse(window.localStorage.getItem("gsb-media-preferences") ?? "{}") as {
  volume?: number;
  lastClip?: string;
};
void preferences;

const root = document.getElementById("app");
if (root) {
  root.setAttribute("data-overtight", "media");
}
