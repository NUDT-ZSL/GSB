export function objectUrl(blob: Blob): string {
  return URL.createObjectURL(blob);
}

export async function displayBlob(
  image: HTMLImageElement,
  blob: Blob
): Promise<string> {
  const url = objectUrl(blob);
  image.src = url;
  try {
    if (typeof image.decode === "function") {
      await image.decode();
    } else if (!image.complete) {
      await new Promise<void>((resolve, reject) => {
        image.addEventListener("load", () => resolve(), { once: true });
        image.addEventListener("error", () => reject(new Error("Image decode failed")), { once: true });
      });
    }
    return url;
  } catch (error) {
    URL.revokeObjectURL(url);
    throw error;
  }
}

export function nextPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}
