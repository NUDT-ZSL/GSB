import "./styles.css";
import { Workbench } from "./engine/workbench";

function resolveScale(): "base" | "triple" {
  const params = new URLSearchParams(window.location.search);
  const value = (params.get("dataset") ?? params.get("scale") ?? "base").toLowerCase();
  return value === "triple" || value === "3x" || value === "three" ? "triple" : "base";
}

async function bootstrap(): Promise<void> {
  const scale = resolveScale();
  const workbench = new Workbench(scale);
  try {
    await workbench.start();
  } catch (error) {
    console.error("[garden] 工作台启动失败", error);
    const subtitle = document.getElementById("project-subtitle");
    if (subtitle) subtitle.textContent = `数据或画布启动失败：${error instanceof Error ? error.message : String(error)}`;
    document.documentElement.dataset.appReady = "error";
  }
}

void bootstrap();
