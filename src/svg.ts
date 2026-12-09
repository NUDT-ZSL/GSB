export interface SvgAttribute {
  name: string;
  value: string;
}

export interface SvgTag {
  name: string;
  lowerName: string;
  attributes: SvgAttribute[];
  selfClosing: boolean;
  closing: boolean;
  start: number;
  end: number;
  elementIndex: number;
}

export interface SvgBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type Matrix = [number, number, number, number, number, number];

export const IDENTITY_MATRIX: Matrix = [1, 0, 0, 1, 0, 0];

const NAMED_ENTITIES: Record<string, string> = {
  amp: "&",
  apos: "'",
  gt: ">",
  lt: "<",
  nbsp: " ",
  quot: '"',
};

function decodeEntitiesOnce(value: string): string {
  return value.replace(
    /&(#x?[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]+);/g,
    (match, entity: string) => {
      if (entity.startsWith("#x")) {
        const code = Number.parseInt(entity.slice(2), 16);
        return Number.isFinite(code) ? String.fromCodePoint(code) : match;
      }
      if (entity.startsWith("#")) {
        const code = Number.parseInt(entity.slice(1), 10);
        return Number.isFinite(code) ? String.fromCodePoint(code) : match;
      }
      return NAMED_ENTITIES[entity] ?? match;
    },
  );
}

function decodeUnicodeEscapes(value: string): string {
  return value
    .replace(/\\u003c/gi, "<")
    .replace(/\\u003e/gi, ">")
    .replace(/\\u0026/gi, "&")
    .replace(/\\u0022/gi, '"')
    .replace(/\\u0027/gi, "'");
}

export function normalizeSvg(input: string): string {
  let value = input.replace(/^\uFEFF/, "").trim();
  value = decodeUnicodeEscapes(value);
  for (let pass = 0; pass < 3; pass += 1) {
    if (/%3[cC]/.test(value) && !value.includes("<")) {
      try {
        value = decodeURIComponent(value);
      } catch {
        break;
      }
    }
    if (/&(?:lt|#60|#x3c);/i.test(value)) {
      value = decodeEntitiesOnce(value);
    } else if (value.includes("&amp;")) {
      value = decodeEntitiesOnce(value);
    } else {
      break;
    }
  }
  const svgStart = value.search(/<svg\b/i);
  if (svgStart >= 0) {
    value = value.slice(svgStart);
  }
  const closeMatches = [...value.matchAll(/<\/svg\s*>/gi)];
  const lastClose = closeMatches.at(-1);
  if (lastClose?.index !== undefined) {
    value = value.slice(0, lastClose.index + lastClose[0].length);
  }
  return value.trim();
}

function findTagEnd(source: string, start: number): number {
  let quote: '"' | "'" | undefined;
  for (let index = start + 1; index < source.length; index += 1) {
    const character = source[index];
    if (quote) {
      if (character === quote) {
        quote = undefined;
      }
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
      continue;
    }
    if (character === ">") {
      return index;
    }
  }
  return -1;
}

function parseAttributes(source: string): SvgAttribute[] {
  const attributes: SvgAttribute[] = [];
  const pattern =
    /([A-Za-z_][A-Za-z0-9_.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/g;
  for (const match of source.matchAll(pattern)) {
    attributes.push({
      name: match[1] ?? "",
      value: match[2] ?? match[3] ?? match[4] ?? "",
    });
  }
  return attributes;
}

export function parseSvgTags(svg: string): SvgTag[] {
  const tags: SvgTag[] = [];
  let cursor = 0;
  let elementIndex = 0;
  while (cursor < svg.length) {
    const start = svg.indexOf("<", cursor);
    if (start < 0) {
      break;
    }
    if (svg.startsWith("<!--", start)) {
      const commentEnd = svg.indexOf("-->", start + 4);
      cursor = commentEnd < 0 ? svg.length : commentEnd + 3;
      continue;
    }
    if (svg.startsWith("<!", start) || svg.startsWith("<?", start)) {
      const declarationEnd = svg.indexOf(">", start + 2);
      cursor = declarationEnd < 0 ? svg.length : declarationEnd + 1;
      continue;
    }
    const end = findTagEnd(svg, start);
    if (end < 0) {
      break;
    }
    const body = svg.slice(start + 1, end).trim();
    const closing = body.startsWith("/");
    const nameMatch = /^\/?\s*([A-Za-z_][A-Za-z0-9_.:-]*)/.exec(body);
    if (!nameMatch) {
      cursor = end + 1;
      continue;
    }
    const name = nameMatch[1] ?? "";
    const attributeSource = body.slice(nameMatch[0].length);
    const selfClosing = !closing && /\/\s*$/.test(attributeSource);
    if (!closing) {
      elementIndex += 1;
    }
    tags.push({
      name,
      lowerName: name.toLowerCase(),
      attributes: parseAttributes(attributeSource),
      selfClosing,
      closing,
      start,
      end,
      elementIndex: closing ? elementIndex : elementIndex,
    });
    cursor = end + 1;
  }
  return tags;
}

export function getAttribute(
  tag: SvgTag,
  ...names: string[]
): string | undefined {
  const wanted = new Set(names.map((name) => name.toLowerCase()));
  return tag.attributes.find((attribute) =>
    wanted.has(attribute.name.toLowerCase()),
  )?.value;
}

export function getElementId(tag: SvgTag): string | undefined {
  return getAttribute(tag, "id");
}

function numericParts(value: string): number[] {
  return [...value.matchAll(/-?\d*\.?\d+(?:e[-+]?\d+)?/gi)]
    .map((match) => Number.parseFloat(match[0]))
    .filter((number) => Number.isFinite(number));
}

export function multiplyMatrix(left: Matrix, right: Matrix): Matrix {
  const [a1, b1, c1, d1, e1, f1] = left;
  const [a2, b2, c2, d2, e2, f2] = right;
  return [
    a1 * a2 + c1 * b2,
    b1 * a2 + d1 * b2,
    a1 * c2 + c1 * d2,
    b1 * c2 + d1 * d2,
    a1 * e2 + c1 * f2 + e1,
    b1 * e2 + d1 * f2 + f1,
  ];
}

export function transformPoint(
  matrix: Matrix,
  x: number,
  y: number,
): [number, number] {
  return [
    matrix[0] * x + matrix[2] * y + matrix[4],
    matrix[1] * x + matrix[3] * y + matrix[5],
  ];
}

function transformMatrixFromValue(value: string): Matrix {
  let matrix: Matrix = [...IDENTITY_MATRIX];
  const pattern = /([A-Za-z]+)\s*\(([^)]*)\)/g;
  for (const match of value.matchAll(pattern)) {
    const name = (match[1] ?? "").toLowerCase();
    const args = numericParts(match[2] ?? "");
    let local: Matrix = [...IDENTITY_MATRIX];
    if (name === "matrix" && args.length >= 6) {
      local = [
        args[0] ?? 1,
        args[1] ?? 0,
        args[2] ?? 0,
        args[3] ?? 1,
        args[4] ?? 0,
        args[5] ?? 0,
      ];
    } else if (name === "translate" && args.length > 0) {
      local = [1, 0, 0, 1, args[0] ?? 0, args[1] ?? 0];
    } else if (name === "translatex" && args.length > 0) {
      local = [1, 0, 0, 1, args[0] ?? 0, 0];
    } else if (name === "translatey" && args.length > 0) {
      local = [1, 0, 0, 1, 0, args[0] ?? 0];
    } else if (name === "scale" && args.length > 0) {
      const scaleX = args[0] ?? 1;
      const scaleY = args[1] ?? scaleX;
      local = [scaleX, 0, 0, scaleY, 0, 0];
    } else if (name === "rotate" && args.length > 0) {
      const radians = ((args[0] ?? 0) * Math.PI) / 180;
      const cosine = Math.cos(radians);
      const sine = Math.sin(radians);
      const centerX = args[1] ?? 0;
      const centerY = args[2] ?? 0;
      if (centerX === 0 && centerY === 0) {
        local = [cosine, sine, -sine, cosine, 0, 0];
      } else {
        local = multiplyMatrix(
          [1, 0, 0, 1, centerX, centerY],
          multiplyMatrix(
            [cosine, sine, -sine, cosine, 0, 0],
            [1, 0, 0, 1, -centerX, -centerY],
          ),
        );
      }
    } else if (name === "skewx" && args.length > 0) {
      local = [1, 0, Math.tan(((args[0] ?? 0) * Math.PI) / 180), 1, 0, 0];
    } else if (name === "skewy" && args.length > 0) {
      local = [1, Math.tan(((args[0] ?? 0) * Math.PI) / 180), 0, 1, 0, 0];
    }
    matrix = multiplyMatrix(matrix, local);
  }
  return matrix;
}

export function parseTransform(value: string | undefined): Matrix {
  return value ? transformMatrixFromValue(value) : [...IDENTITY_MATRIX];
}

export function matrixScale(matrix: Matrix): number {
  return Math.max(
    Math.hypot(matrix[0], matrix[1]),
    Math.hypot(matrix[2], matrix[3]),
  );
}

function boxFromPoints(points: Array<[number, number]>): SvgBox | undefined {
  if (points.length === 0) {
    return undefined;
  }
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const [x, y] of points) {
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  }
  return {
    x: minX,
    y: minY,
    width: maxX - minX,
    height: maxY - minY,
  };
}

function collectPathPoints(pathData: string): Array<[number, number]> {
  const tokens = pathData.match(/[A-Za-z]|-?\d*\.?\d+(?:e[-+]?\d+)?/gi) ?? [];
  const points: Array<[number, number]> = [];
  let index = 0;
  let command = "";
  let x = 0;
  let y = 0;
  let startX = 0;
  let startY = 0;
  let lastControlX = 0;
  let lastControlY = 0;
  let previousQuadraticX = 0;
  let previousQuadraticY = 0;
  let previousCommand = "";

  while (index < tokens.length) {
    const token = tokens[index] ?? "";
    if (/^[A-Za-z]$/.test(token)) {
      command = token;
      index += 1;
      if (command.toUpperCase() === "Z") {
        x = startX;
        y = startY;
        points.push([x, y]);
        previousCommand = command;
        continue;
      }
    }
    if (!/[A-Za-z]/.test(command)) {
      index += 1;
      continue;
    }
    const upper = command.toUpperCase();
    const relative = command !== upper;
    const numbers = tokens
      .slice(index)
      .filter((candidate) => !/^[A-Za-z]$/.test(candidate))
      .map((candidate) => Number.parseFloat(candidate));
    const read = (offset: number, fallback = 0): number =>
      numbers[offset] ?? fallback;
    const advance = (count: number): void => {
      index += count;
    };

    if (upper === "M" && numbers.length >= 2) {
      x = relative ? x + read(0) : read(0);
      y = relative ? y + read(1) : read(1);
      startX = x;
      startY = y;
      points.push([x, y]);
      advance(2);
      previousCommand = command;
      command = relative ? "l" : "L";
    } else if (upper === "L" && numbers.length >= 2) {
      x = relative ? x + read(0) : read(0);
      y = relative ? y + read(1) : read(1);
      points.push([x, y]);
      advance(2);
      previousCommand = command;
    } else if (upper === "H" && numbers.length >= 1) {
      x = relative ? x + read(0) : read(0);
      points.push([x, y]);
      advance(1);
      previousCommand = command;
    } else if (upper === "V" && numbers.length >= 1) {
      y = relative ? y + read(0) : read(0);
      points.push([x, y]);
      advance(1);
      previousCommand = command;
    } else if (upper === "C" && numbers.length >= 6) {
      const control1X = relative ? x + read(0) : read(0);
      const control1Y = relative ? y + read(1) : read(1);
      const control2X = relative ? x + read(2) : read(2);
      const control2Y = relative ? y + read(3) : read(3);
      x = relative ? x + read(4) : read(4);
      y = relative ? y + read(5) : read(5);
      points.push([control1X, control1Y], [control2X, control2Y], [x, y]);
      lastControlX = control2X;
      lastControlY = control2Y;
      advance(6);
      previousCommand = command;
    } else if (
      (upper === "S" || upper === "Q") &&
      numbers.length >= (upper === "S" ? 4 : 4)
    ) {
      const controlX = relative ? x + read(0) : read(0);
      const controlY = relative ? y + read(1) : read(1);
      const endX = relative ? x + read(2) : read(2);
      const endY = relative ? y + read(3) : read(3);
      if (upper === "S") {
        if (
          previousCommand.toUpperCase() === "C" ||
          previousCommand.toUpperCase() === "S"
        ) {
          points.push(
            [2 * x - lastControlX, 2 * y - lastControlY],
            [controlX, controlY],
            [endX, endY],
          );
        } else {
          points.push([controlX, controlY], [endX, endY]);
        }
        lastControlX = controlX;
        lastControlY = controlY;
      } else {
        points.push([controlX, controlY], [endX, endY]);
        previousQuadraticX = controlX;
        previousQuadraticY = controlY;
      }
      x = endX;
      y = endY;
      advance(4);
      previousCommand = command;
    } else if (
      upper === "T" &&
      numbers.length >= 2
    ) {
      const endX = relative ? x + read(0) : read(0);
      const endY = relative ? y + read(1) : read(1);
      const controlX =
        previousCommand.toUpperCase() === "Q" ||
        previousCommand.toUpperCase() === "T"
          ? 2 * x - previousQuadraticX
          : x;
      const controlY =
        previousCommand.toUpperCase() === "Q" ||
        previousCommand.toUpperCase() === "T"
          ? 2 * y - previousQuadraticY
          : y;
      points.push([controlX, controlY], [endX, endY]);
      previousQuadraticX = controlX;
      previousQuadraticY = controlY;
      x = endX;
      y = endY;
      advance(2);
      previousCommand = command;
    } else if (upper === "A" && numbers.length >= 7) {
      x = relative ? x + read(5) : read(5);
      y = relative ? y + read(6) : read(6);
      points.push([x, y]);
      advance(7);
      previousCommand = command;
    } else {
      index += 1;
    }
  }

  return points;
}

export function rawElementBox(tag: SvgTag): SvgBox | undefined {
  const name = tag.lowerName;
  const x = numericParts(getAttribute(tag, "x") ?? "0")[0] ?? 0;
  const y = numericParts(getAttribute(tag, "y") ?? "0")[0] ?? 0;
  if (name === "rect") {
    const width = numericParts(getAttribute(tag, "width") ?? "0")[0] ?? 0;
    const height = numericParts(getAttribute(tag, "height") ?? "0")[0] ?? 0;
    return { x, y, width, height };
  }
  if (name === "circle") {
    const centerX = numericParts(getAttribute(tag, "cx") ?? "0")[0] ?? 0;
    const centerY = numericParts(getAttribute(tag, "cy") ?? "0")[0] ?? 0;
    const radiusX = numericParts(getAttribute(tag, "r") ?? "0")[0] ?? 0;
    const radiusY = radiusX;
    return {
      x: centerX - radiusX,
      y: centerY - radiusY,
      width: radiusX * 2,
      height: radiusY * 2,
    };
  }
  if (name === "ellipse") {
    const centerX = numericParts(getAttribute(tag, "cx") ?? "0")[0] ?? 0;
    const centerY = numericParts(getAttribute(tag, "cy") ?? "0")[0] ?? 0;
    const radiusX = numericParts(getAttribute(tag, "rx") ?? "0")[0] ?? 0;
    const radiusY = numericParts(getAttribute(tag, "ry") ?? "0")[0] ?? 0;
    return {
      x: centerX - radiusX,
      y: centerY - radiusY,
      width: radiusX * 2,
      height: radiusY * 2,
    };
  }
  if (name === "line") {
    const x2 = numericParts(getAttribute(tag, "x2") ?? "0")[0] ?? 0;
    const y2 = numericParts(getAttribute(tag, "y2") ?? "0")[0] ?? 0;
    return {
      x: Math.min(x, x2),
      y: Math.min(y, y2),
      width: Math.abs(x2 - x),
      height: Math.abs(y2 - y),
    };
  }
  if (name === "path") {
    return boxFromPoints(collectPathPoints(getAttribute(tag, "d") ?? ""));
  }
  if (name === "polygon" || name === "polyline") {
    const numbers = numericParts(getAttribute(tag, "points") ?? "");
    const points: Array<[number, number]> = [];
    for (let index = 0; index + 1 < numbers.length; index += 2) {
      points.push([numbers[index] ?? 0, numbers[index + 1] ?? 0]);
    }
    return boxFromPoints(points);
  }
  if (name === "text" || name === "use") {
    return { x, y, width: 0, height: 0 };
  }
  return undefined;
}

export function transformedElementBox(
  tag: SvgTag,
  matrix: Matrix,
): SvgBox | undefined {
  const box = rawElementBox(tag);
  if (!box) {
    return undefined;
  }
  const corners: Array<[number, number]> = [
    [box.x, box.y],
    [box.x + box.width, box.y],
    [box.x, box.y + box.height],
    [box.x + box.width, box.y + box.height],
  ];
  return boxFromPoints(corners.map(([x, y]) => transformPoint(matrix, x, y)));
}

export function intersectBoxes(
  left: SvgBox,
  right: SvgBox,
): SvgBox | undefined {
  const x = Math.max(left.x, right.x);
  const y = Math.max(left.y, right.y);
  const rightEdge = Math.min(left.x + left.width, right.x + right.width);
  const bottomEdge = Math.min(left.y + left.height, right.y + right.height);
  if (rightEdge <= x || bottomEdge <= y) {
    return undefined;
  }
  return { x, y, width: rightEdge - x, height: bottomEdge - y };
}

export function extractViewBox(svg: string): SvgBox {
  const svgMatch = /<svg\b[^>]*>/i.exec(svg);
  if (!svgMatch) {
    return { x: 0, y: 0, width: 400, height: 300 };
  }
  const tags = parseSvgTags(svgMatch[0]);
  const root = tags.find((tag) => tag.lowerName === "svg");
  const numbers = numericParts(getAttribute(root ?? tags[0]!, "viewBox") ?? "");
  if (numbers.length >= 4) {
    return {
      x: numbers[0] ?? 0,
      y: numbers[1] ?? 0,
      width: numbers[2] ?? 400,
      height: numbers[3] ?? 300,
    };
  }
  return { x: 0, y: 0, width: 400, height: 300 };
}
