import { createHash } from 'node:crypto';
import { mkdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const GENERATED_AT = '2026-12-10T08:00:00+08:00';

export const SEGMENTS = [
  { id: 'seg-west-ridge', name: '西岭段', terrain: '山脊栈道', lengthM: 2160, anchor: [92, 724], elevation: 820 },
  { id: 'seg-pine-valley', name: '松谷段', terrain: '针叶林谷道', lengthM: 1840, anchor: [214, 566], elevation: 980 },
  { id: 'seg-cloud-pass', name: '云垭段', terrain: '高海拔垭口', lengthM: 1520, anchor: [366, 650], elevation: 1120 },
  { id: 'seg-brook-bridge', name: '溪桥段', terrain: '溪流木桥', lengthM: 1380, anchor: [505, 392], elevation: 1380 },
  { id: 'seg-east-slope', name: '东坡段', terrain: '边坡步道', lengthM: 1760, anchor: [650, 474], elevation: 1260 },
  { id: 'seg-north-loop', name: '北环线', terrain: '环山回路', lengthM: 2040, anchor: [782, 252], elevation: 1560 },
  { id: 'seg-return-gate', name: '归途闸口', terrain: '返程铺装', lengthM: 980, anchor: [910, 332], elevation: 1420 },
];

const FACILITIES = [
  ['view-deck', '观景平台', '平台木板与栏杆完好'],
  ['boardwalk', '木栈道', '局部防滑条需要复查'],
  ['guardrail', '安全护栏', '连接件无松动'],
  ['brook-bridge', '溪桥', '桥面积水已处理'],
  ['way-sign', '指示牌', '牌面清晰'],
  ['shelter', '休息亭', '屋面排水正常'],
  ['waste-point', '垃圾收集点', '清运记录完整'],
  ['water-station', '补水站', '水质巡检合格'],
  ['slope-marker', '边坡警示', '警示标识在位'],
  ['entry-gate', '入口闸机', '离线核验正常'],
];

const ANNOTATION_TEMPLATES = [
  ['护栏紧固复查', '发现一段护栏螺栓松动，已临时加固，需要出队携带扭矩扳手复核。', '周岚'],
  ['倒木通行确认', '松谷段两处倒木已清理，断面新鲜，后续暴雨后需再次巡查。', '陈屿'],
  ['路标褪色登记', '云垭段三号路标文字褪色，已拍照存档，建议更换反光贴膜。', '林禾'],
  ['桥面青苔处理', '溪桥桥面积苔，已铺设防滑垫；下次携带除苔工具。', '赵岩'],
  ['落石风险点', '东坡段边坡有新增碎石，已设置临时警示，雨季后重点观察。', '周岚'],
  ['补水点补给', '北环线补水站水量正常，滤芯剩余约 38%。', '孙桥'],
  ['离线交接备注', '上一段巡查记录已同步到本面板；弱网环境下可继续编辑本地标注。', '陈屿'],
  ['设施照片补拍', '观景平台照片角度偏逆光，已补充一张近景照片并关联本点。', '林禾'],
];

function mulberry32(seed) {
  return function random() {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function round(value, digits = 2) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function isoDate(rng, monthBase = 9) {
  const month = monthBase + Math.floor(rng() * 3);
  const day = 1 + Math.floor(rng() * 27);
  const hour = 6 + Math.floor(rng() * 12);
  const minute = Math.floor(rng() * 60);
  return `2026-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00+08:00`;
}

function svgPhoto({ id, title, subtitle, hue, width, height, detail }) {
  const mountain = detail
    ? `<path d="M0 ${height * 0.72} L${width * 0.16} ${height * 0.42} L${width * 0.29} ${height * 0.62} L${width * 0.43} ${height * 0.34} L${width * 0.61} ${height * 0.66} L${width * 0.76} ${height * 0.45} L${width} ${height * 0.68} V${height} H0 Z" fill="hsl(${(hue + 18) % 360} 34% 38%)" opacity="0.92"/>
<path d="M0 ${height * 0.82} C${width * 0.18} ${height * 0.72} ${width * 0.31} ${height * 0.91} ${width * 0.52} ${height * 0.80} S${width * 0.82} ${height * 0.72} ${width} ${height * 0.83} V${height} H0 Z" fill="#244f43"/>
<g opacity="0.9">${Array.from({ length: 9 }, (_, index) => {
      const x = 34 + index * (width - 68) / 8;
      const y = height * 0.78 + Math.sin(index * 1.7) * 18;
      return `<rect x="${round(x)}" y="${round(y)}" width="5" height="${round(height * 0.12)}" rx="2" fill="#173a31"/><circle cx="${round(x + 2.5)}" cy="${round(y - 4)}" r="${round(10 + (index % 3) * 2)}" fill="#2f6b57"/>`;
    }).join('')}</g>`
    : `<path d="M0 ${height * 0.74} L${width * 0.22} ${height * 0.48} L${width * 0.42} ${height * 0.70} L${width * 0.62} ${height * 0.40} L${width * 0.82} ${height * 0.70} L${width} ${height * 0.52} V${height} H0 Z" fill="hsl(${(hue + 18) % 360} 34% 42%)"/>
<path d="M0 ${height * 0.84} C${width * 0.25} ${height * 0.76} ${width * 0.45} ${height * 0.92} ${width * 0.68} ${height * 0.82} S${width * 0.9} ${height * 0.78} ${width} ${height * 0.86} V${height} H0 Z" fill="#285747"/>`;
  const fontSize = Math.round(height * 0.075);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="${title}">
<defs><linearGradient id="sky-${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="hsl(${hue} 68% 72%)"/><stop offset="1" stop-color="hsl(${(hue + 42) % 360} 62% 88%)"/></linearGradient></defs>
<rect width="${width}" height="${height}" fill="url(#sky-${id})"/>
<circle cx="${width * 0.82}" cy="${height * 0.2}" r="${height * 0.105}" fill="#fff4c7" opacity="0.92"/>
${mountain}
<rect x="${width * 0.055}" y="${height * 0.76}" width="${width * 0.62}" height="${height * 0.17}" rx="${height * 0.025}" fill="rgba(255,255,255,0.9)"/>
<text x="${width * 0.08}" y="${height * 0.835}" font-family="sans-serif" font-size="${fontSize}" font-weight="700" fill="#17352c">${title}</text>
<text x="${width * 0.08}" y="${height * 0.905}" font-family="sans-serif" font-size="${Math.round(fontSize * 0.58)}" fill="#31564b">${subtitle}</text>
</svg>\n`;
}

function sha256(content) {
  return createHash('sha256').update(content).digest('hex');
}

export function generateScale(scale = 1, options = {}) {
  const rng = mulberry32(0x5eed + scale * 1009);
  const dataDir = path.join(ROOT, 'src', 'data');
  const photoDir = options.photoDir || path.join(ROOT, 'public', 'photos');
  mkdirSync(dataDir, { recursive: true });
  rmSync(photoDir, { recursive: true, force: true });
  mkdirSync(photoDir, { recursive: true });

  const pointCount = 600 * scale;
  const photoCount = 250 * scale;
  const climateCount = 90 * scale;
  const annotationCount = 40 * scale;
  const segmentCount = SEGMENTS.length - 1;
  const basePerSegment = Math.floor(pointCount / segmentCount);
  const remainder = pointCount % segmentCount;

  const segments = SEGMENTS.slice(0, segmentCount).map((segment, index) => ({
    id: segment.id,
    name: segment.name,
    terrain: segment.terrain,
    lengthM: segment.lengthM,
    anchor: segment.anchor,
    elevationM: segment.elevation,
    order: index + 1,
  }));

  const points = [];
  let globalIndex = 0;
  let distance = 0;
  for (let segmentIndex = 0; segmentIndex < segmentCount; segmentIndex += 1) {
    const start = SEGMENTS[segmentIndex];
    const end = SEGMENTS[segmentIndex + 1];
    const count = basePerSegment + (segmentIndex < remainder ? 1 : 0);
    for (let local = 0; local < count; local += 1) {
      const u = count === 1 ? 0 : local / (count - 1);
      const envelope = Math.sin(Math.PI * u);
      const wave = Math.sin(u * Math.PI * 5 + segmentIndex * 0.9);
      const x = round(start.anchor[0] + (end.anchor[0] - start.anchor[0]) * u + envelope * wave * 18, 2);
      const y = round(start.anchor[1] + (end.anchor[1] - start.anchor[1]) * u + envelope * Math.cos(u * Math.PI * 4 + segmentIndex) * 22, 2);
      const elevation = Math.round(
        start.elevation + (end.elevation - start.elevation) * u + envelope * (42 * Math.sin(u * 8 + segmentIndex) + 18 * rng()),
      );
      if (globalIndex > 0) {
        const previous = points[globalIndex - 1];
        distance += Math.hypot(x - previous.x, y - previous.y) * 2.2;
      }
      points.push({
        id: `TP-${String(globalIndex + 1).padStart(5, '0')}`,
        segmentId: segments[segmentIndex].id,
        order: globalIndex,
        x,
        y,
        elevationM: elevation,
        distanceM: Math.round(distance),
      });
      globalIndex += 1;
    }
  }

  const photos = [];
  for (let index = 0; index < photoCount; index += 1) {
    const pointIndex = Math.min(pointCount - 1, Math.floor(((index + 0.5) * pointCount) / photoCount));
    const point = points[pointIndex];
    const segment = segments.find((item) => item.id === point.segmentId);
    const facility = FACILITIES[index % FACILITIES.length];
    const serial = String(index + 1).padStart(4, '0');
    const id = `PH-${serial}`;
    const title = `${segment.name} · ${facility[1]}`;
    const subtitle = `${id} ${facility[2]}`;
    const hue = Math.floor(rng() * 360);
    const thumbFile = `thumb-${serial}.svg`;
    const fullFile = `photo-${serial}.svg`;
    writeFileSync(path.join(photoDir, thumbFile), svgPhoto({ id: `${id}-T`, title, subtitle, hue, width: 240, height: 160, detail: false }), 'utf8');
    writeFileSync(path.join(photoDir, fullFile), svgPhoto({ id, title, subtitle, hue, width: 960, height: 640, detail: true }), 'utf8');
    photos.push({
      id,
      segmentId: segment.id,
      pointId: point.id,
      pointOrder: point.order,
      title,
      facilityType: facility[0],
      conditionNote: facility[2],
      capturedAt: isoDate(rng),
      thumb: `photos/${thumbFile}`,
      src: `photos/${fullFile}`,
      width: 960,
      height: 640,
      hue,
    });
  }

  const climateRecords = [];
  for (let index = 0; index < climateCount; index += 1) {
    const segment = segments[index % segmentCount];
    const month = (index % 12) + 1;
    const seasonal = Math.sin(((month - 1) / 12) * Math.PI * 2);
    climateRecords.push({
      id: `CL-${String(index + 1).padStart(4, '0')}`,
      segmentId: segment.id,
      month,
      temperatureC: round(12 + seasonal * 11 + (rng() - 0.5) * 3, 1),
      rainfallMm: Math.round(Math.max(2, 38 + (1 - seasonal) * 72 + rng() * 24)),
      windKmh: Math.round(8 + rng() * 22 + Math.abs(seasonal) * 6),
      humidityPct: Math.round(58 + rng() * 34),
      observedAt: `2026-${String(month).padStart(2, '0')}-${String(8 + (index % 18)).padStart(2, '0')}T09:00:00+08:00`,
    });
  }

  const annotations = [];
  const perSegment = Math.floor(annotationCount / segmentCount);
  const annotationRemainder = annotationCount % segmentCount;
  let annotationIndex = 0;
  for (let segmentIndex = 0; segmentIndex < segmentCount; segmentIndex += 1) {
    const count = perSegment + (segmentIndex < annotationRemainder ? 1 : 0);
    const segmentPoints = points.filter((point) => point.segmentId === segments[segmentIndex].id);
    for (let local = 0; local < count; local += 1) {
      const template = ANNOTATION_TEMPLATES[annotationIndex % ANNOTATION_TEMPLATES.length];
      const point = segmentPoints[Math.min(segmentPoints.length - 1, Math.floor(((local + 0.5) * segmentPoints.length) / count))];
      const id = `AN-${String(annotationIndex + 1).padStart(4, '0')}`;
      const updatedAt = isoDate(rng, 10);
      annotations.push({
        id,
        segmentId: segments[segmentIndex].id,
        pointId: point.id,
        pointOrder: point.order,
        x: round(point.x + (rng() - 0.5) * 26, 2),
        y: round(point.y + (rng() - 0.5) * 26, 2),
        title: template[0],
        body: template[1],
        author: template[2],
        createdAt: updatedAt,
        updatedAt,
        source: 'seed',
      });
      annotationIndex += 1;
    }
  }

  const segmentIndexById = new Map(segments.map((segment, index) => [segment.id, index]));
  const coreData = {
    meta: {
      project: 'trail-patrol-map',
      scale,
      generatedAt: GENERATED_AT,
      coordinateSystem: 'local-trail-grid-1000',
      encoding: 'compact-rows-v1',
      counts: { segments: segments.length, points: points.length, annotations: annotations.length },
    },
    segments,
    points: points.map((point) => [
      point.order,
      segmentIndexById.get(point.segmentId),
      point.x,
      point.y,
      point.elevationM,
      point.distanceM,
    ]),
    annotations: annotations.map((annotation, index) => [
      index,
      segmentIndexById.get(annotation.segmentId),
      annotation.pointOrder,
      annotation.x,
      annotation.y,
      annotation.title,
      annotation.body,
      annotation.author,
      annotation.updatedAt,
    ]),
  };
  const photoCatalog = {
    meta: { scale, generatedAt: GENERATED_AT, count: photos.length },
    photos,
  };
  const climateData = {
    meta: { scale, generatedAt: GENERATED_AT, count: climateRecords.length },
    records: climateRecords,
  };

  const coreJson = JSON.stringify(coreData);
  const photoJson = JSON.stringify(photoCatalog);
  const climateJson = JSON.stringify(climateData);
  writeFileSync(path.join(dataDir, 'core-data.json'), coreJson, 'utf8');
  writeFileSync(path.join(dataDir, 'photo-catalog.json'), photoJson, 'utf8');
  writeFileSync(path.join(dataDir, 'climate-data.json'), climateJson, 'utf8');

  const manifest = {
    scale,
    generatedAt: GENERATED_AT,
    counts: { points: pointCount, photos: photoCount, climate: climateCount, annotations: annotationCount, segments: segments.length },
    files: {
      'src/data/core-data.json': { bytes: Buffer.byteLength(coreJson), sha256: sha256(coreJson) },
      'src/data/photo-catalog.json': { bytes: Buffer.byteLength(photoJson), sha256: sha256(photoJson) },
      'src/data/climate-data.json': { bytes: Buffer.byteLength(climateJson), sha256: sha256(climateJson) },
      'public/photos': { files: photoCount * 2, bytes: 0 },
    },
  };
  const photoBytes = photos.reduce((sum, photo) => {
    return sum + statSafe(path.join(photoDir, path.basename(photo.thumb))) + statSafe(path.join(photoDir, path.basename(photo.src)));
  }, 0);
  manifest.files['public/photos'].bytes = photoBytes;
  mkdirSync(path.join(ROOT, 'reports'), { recursive: true });
  writeFileSync(path.join(ROOT, 'reports', `data-manifest-scale${scale}.json`), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  return manifest;
}

function statSafe(file) {
  try {
    return statSync(file).size;
  } catch {
    return 0;
  }
}

if (fileURLToPath(import.meta.url) === path.resolve(process.argv[1] || '')) {
  const scaleArg = process.argv.find((arg) => arg.startsWith('--scale='));
  const scale = scaleArg ? Number(scaleArg.split('=')[1]) : 1;
  const manifest = generateScale(scale);
  console.log(JSON.stringify(manifest, null, 2));
}
