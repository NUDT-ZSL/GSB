// 构建期由 Vite define 注入；本地 dev 与审计均可读取。
declare global {
  interface Window {
    __BUILD_ID__?: string;
    __GIT_HEAD__?: string;
  }
}

export {};
