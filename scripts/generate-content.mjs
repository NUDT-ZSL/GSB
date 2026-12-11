import { createHash } from "node:crypto";
import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const WIDTH = 1600;
const HEIGHT = 1000;

const PALETTES = [
  ["#12201d", "#29473c", "#8fc8aa", "#d7bd7c"],
  ["#211a15", "#4a3425", "#c9925c", "#ead39c"],
  ["#13201f", "#314744", "#86b9ae", "#d2ae67"],
  ["#1b2018", "#40533b", "#b6c99a", "#dbc474"],
  ["#271b18", "#594139", "#d69a7e", "#dfc995"],
  ["#182024", "#344b57", "#92b5c2", "#d8bc80"],
  ["#261c17", "#5b3d2d", "#c88962", "#dec085"],
  ["#1a2220", "#42564e", "#b8d0c0", "#d6b774"],
  ["#241713", "#5a2e25", "#d26f55", "#d9bb83"],
  ["#142028", "#2c4b61", "#7fb1d0", "#d9bf80"],
  ["#211d15", "#554527", "#ceb36a", "#f0d7a0"],
  ["#1e1b22", "#493a52", "#c7a9cf", "#ddc084"],
  ["#251917", "#643c30", "#d88361", "#e5c48e"],
  ["#1c211c", "#424e39", "#b2bf83", "#e0bc72"],
  ["#171b1c", "#343b3b", "#9a8f84", "#d4b77e"],
  ["#221815", "#58362a", "#d19870", "#e2c997"],
  ["#17201f", "#3d4e49", "#9fc0b1", "#d6b678"],
  ["#20201a", "#4c4d36", "#c8c590", "#dbc27f"],
  ["#14221e", "#355344", "#94c3a5", "#ddc07a"],
  ["#1d1a21", "#463b50", "#b5a4c9", "#e1c68f"]
];

const MOTIFS = [
  "vase", "ding", "basin", "bi", "figurine", "mirror", "cup", "ewer",
  "box", "plate", "buddha", "bowl", "bead", "horse", "teaBowl", "guardian",
  "hook", "musician", "censer", "goblet"
];

function mulberry32(seed) {
  let value = seed >>> 0;
  return () => {
    value += 0x6d2b79f5;
    let t = value;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function number(value) {
  return Math.round(value * 10) / 10;
}

function svgEscape(value) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function silhouette(motif) {
  const silhouettes = {
    vase: "M682 295 C718 311 735 334 742 363 L747 410 C772 446 854 496 859 571 C865 666 808 743 800 758 C791 741 735 665 742 570 C746 498 825 446 851 410 L856 363 C862 332 879 310 915 295 C848 282 748 282 682 295 Z",
    ding: "M590 397 C658 365 942 365 1010 397 L980 590 C953 649 861 688 800 688 C739 688 647 649 620 590 Z M626 584 L569 749 L642 749 L689 620 Z M974 584 L1031 749 L958 749 L911 620 Z M684 388 C687 315 721 282 800 282 C879 282 913 315 916 388 L876 413 C872 355 850 331 800 331 C750 331 728 355 724 413 Z",
    basin: "M555 382 C665 348 935 348 1045 382 L1008 613 C971 694 876 730 800 730 C724 730 629 694 592 613 Z M532 374 L1068 374 L1068 414 L532 414 Z M593 559 C690 584 910 584 1007 559",
    bi: "M800 225 C992 225 1148 381 1148 573 C1148 765 992 921 800 921 C608 921 452 765 452 573 C452 381 608 225 800 225 Z M800 414 C712 414 640 486 640 574 C640 662 712 734 800 734 C888 734 960 662 960 574 C960 486 888 414 800 414 Z",
    figurine: "M748 282 C748 237 785 207 820 213 C855 219 872 251 861 287 C853 315 830 329 805 329 C775 329 748 309 748 282 Z M716 344 C763 326 839 326 884 347 L923 531 L884 548 L857 473 L870 762 L733 762 L744 473 L718 548 L681 531 Z",
    mirror: "M800 218 C997 218 1157 378 1157 575 C1157 772 997 932 800 932 C603 932 443 772 443 575 C443 378 603 218 800 218 Z M800 277 C965 277 1098 410 1098 575 C1098 740 965 873 800 873 C635 873 502 740 502 575 C502 410 635 277 800 277 Z M800 500 C842 500 876 534 876 576 C876 618 842 652 800 652 C758 652 724 618 724 576 C724 534 758 500 800 500 Z",
    cup: "M647 405 C727 382 873 382 953 405 L921 680 C905 739 858 772 800 772 C742 772 695 739 679 680 Z M630 385 C720 353 880 353 970 385 L970 420 L630 420 Z",
    ewer: "M695 294 C748 266 848 266 901 294 L914 364 C948 418 965 514 935 606 C907 692 861 741 800 741 C739 741 693 692 665 606 C635 514 652 418 686 364 Z M690 315 C630 354 590 403 578 455 L617 474 C638 429 666 395 705 371 Z M910 373 C970 415 1025 456 1078 512 L1043 542 C987 496 944 462 900 437 Z M734 284 L742 208 C765 197 835 197 858 208 L866 284 Z",
    box: "M518 489 L560 384 C655 347 945 347 1040 384 L1082 489 L1082 688 C1023 742 577 742 518 688 Z M508 477 C621 432 979 432 1092 477 L1088 526 C976 562 624 562 512 526 Z",
    plate: "M448 497 C514 373 653 316 800 316 C947 316 1086 373 1152 497 C1117 654 967 735 800 735 C633 735 483 654 448 497 Z M540 499 C617 420 699 389 800 389 C901 389 983 420 1060 499 C1026 598 927 650 800 650 C673 650 574 598 540 499 Z",
    buddha: "M800 214 C844 214 874 247 874 292 C874 329 854 355 826 366 L875 409 L900 482 L967 528 L931 596 C891 560 849 544 800 544 C751 544 709 560 669 596 L633 528 L700 482 L725 409 L774 366 C746 355 726 329 726 292 C726 247 756 214 800 214 Z M560 739 C616 655 699 613 800 613 C901 613 984 655 1040 739 L1031 801 L569 801 Z",
    bowl: "M520 421 C622 386 978 386 1080 421 L1029 610 C1002 691 911 741 800 741 C689 741 598 691 571 610 Z M500 398 C620 354 980 354 1100 398 L1094 432 L506 432 Z",
    bead: "M800 432 C876 432 927 504 904 583 C885 649 846 701 800 701 C754 701 715 649 696 583 C673 504 724 432 800 432 Z",
    horse: "M563 561 C615 463 690 394 789 360 L811 290 C819 262 850 250 874 265 L942 310 C961 323 955 354 933 360 L869 373 C864 428 880 467 922 506 L996 577 L967 631 L882 579 C840 555 817 544 803 520 L752 604 L746 768 L682 768 L690 604 C655 619 616 640 574 664 L526 610 Z M865 319 C879 315 891 321 895 334 C899 347 891 359 877 362 C863 365 851 356 849 344 C847 331 853 323 865 319 Z",
    teaBowl: "M516 407 C620 370 980 370 1084 407 L1029 609 C1004 682 910 729 800 729 C690 729 596 682 571 609 Z M498 386 C618 344 982 344 1102 386 L1097 421 L503 421 Z M721 739 L879 739 L889 795 L711 795 Z",
    guardian: "M724 245 C728 201 768 179 806 190 C843 201 856 238 841 272 C830 297 805 309 780 307 C745 304 721 281 724 245 Z M673 326 C731 300 869 300 927 326 L971 515 L914 547 L892 487 L891 735 L709 735 L708 487 L686 547 L629 515 Z M699 735 L730 886 L780 886 L783 769 L817 769 L820 886 L870 886 L901 735 Z",
    hook: "M598 363 C704 332 897 332 1001 363 L1018 427 C926 461 761 465 641 446 L585 508 C549 543 499 525 501 484 C503 451 530 432 558 433 L642 434 L633 405 L598 397 Z",
    musician: "M781 245 C798 215 832 201 861 215 C890 229 897 266 880 294 C865 319 833 326 808 315 C782 304 769 274 781 245 Z M726 357 C763 336 838 336 875 357 L900 511 L852 540 L830 478 L843 731 L757 731 L770 478 L748 540 L700 511 Z M556 589 C623 536 705 515 786 529 L774 595 C715 585 654 601 606 638 Z",
    censer: "M575 407 C665 366 935 366 1025 407 L989 591 C959 660 881 695 800 695 C719 695 641 660 611 591 Z M553 385 C671 344 929 344 1047 385 L1042 422 L558 422 Z M623 591 L578 731 L642 731 L686 628 Z M977 591 L1022 731 L958 731 L914 628 Z M751 696 L849 696 L854 752 L746 752 Z",
    goblet: "M598 399 C685 365 915 365 1002 399 L953 581 C929 650 872 686 800 686 C728 686 671 650 647 581 Z M577 378 C687 338 913 338 1023 378 L1017 414 L583 414 Z M756 684 L748 788 L671 842 L929 842 L852 788 L844 684 Z"
  };
  return silhouettes[motif] ?? silhouettes.vase;
}

function objectBounds(motif) {
  const bounds = {
    vase: [660, 282, 940, 762],
    ding: [525, 280, 1075, 755],
    basin: [525, 348, 1075, 735],
    bi: [445, 220, 1155, 930],
    figurine: [680, 210, 925, 770],
    mirror: [438, 215, 1162, 938],
    cup: [625, 352, 975, 782],
    ewer: [575, 198, 1085, 745],
    box: [505, 345, 1095, 742],
    plate: [442, 312, 1158, 742],
    buddha: [550, 210, 1050, 805],
    bowl: [495, 352, 1105, 742],
    bead: [685, 425, 915, 710],
    horse: [520, 245, 1000, 770],
    teaBowl: [493, 342, 1107, 798],
    guardian: [622, 176, 978, 890],
    hook: [493, 330, 1025, 548],
    musician: [548, 198, 902, 738],
    censer: [550, 340, 1050, 755],
    goblet: [570, 334, 1030, 846]
  };
  return bounds[motif] ?? bounds.vase;
}

function motifShape(motif, fill, stroke, opacity = 1, strokeWidth = 2) {
  return `<path d="${silhouette(motif)}" fill="${fill}" stroke="${stroke}" stroke-width="${strokeWidth}" opacity="${opacity}"/>`;
}

function makeShapes(motif, budget, rng, lineMode, palette) {
  const shapes = [];
  if (budget <= 0) return shapes;

  const [x1, y1, x2, y2] = objectBounds(motif);
  const width = x2 - x1;
  const height = y2 - y1;
  const cx = (x1 + x2) / 2;
  const cy = (y1 + y2) / 2;
  const accent = palette[2];
  const gold = palette[3];
  const ink = "#3b3025";
  const add = (shape) => {
    if (shapes.length < budget) shapes.push(shape);
  };

  if (lineMode) {
    add(motifShape(motif, "none", ink, 1, 3.2));
  } else {
    add(motifShape(motif, accent, gold, 0.95, 2.4));
  }

  const bands = Math.max(0, Math.floor((budget - 1) * 0.16));
  for (let index = 0; index < bands; index += 1) {
    const ratio = (index + 1) / (bands + 1);
    const y = y1 + height * (0.12 + ratio * 0.72);
    const inset = width * (0.08 + rng() * 0.08);
    add(
      lineMode
        ? `<path d="M${number(x1 + inset)} ${number(y)} Q${number(cx)} ${number(y - 18 + rng() * 36)} ${number(x2 - inset)} ${number(y)}" fill="none" stroke="${ink}" stroke-width="${number(1.2 + rng() * 1.2)}" opacity=".78"/>`
        : `<path d="M${number(x1 + inset)} ${number(y)} Q${number(cx)} ${number(y - 18 + rng() * 36)} ${number(x2 - inset)} ${number(y)}" fill="none" stroke="${rng() > 0.55 ? gold : palette[1]}" stroke-width="${number(2 + rng() * 3)}" opacity="${number(0.38 + rng() * 0.5)}"/>`
    );
  }

  const motifs = Math.max(0, Math.floor((budget - shapes.length) * 0.48));
  for (let index = 0; index < motifs; index += 1) {
    const angle = rng() * Math.PI * 2;
    const radius = Math.sqrt(rng());
    const px = cx + Math.cos(angle) * radius * width * 0.34;
    const py = cy + Math.sin(angle) * radius * height * 0.31;
    const size = 5 + rng() * Math.min(width, height) * 0.07;
    const kind = index % 5;
    if (kind === 0) {
      add(
        lineMode
          ? `<circle cx="${number(px)}" cy="${number(py)}" r="${number(size)}" fill="none" stroke="${ink}" stroke-width="1.5" opacity=".82"/>`
          : `<circle cx="${number(px)}" cy="${number(py)}" r="${number(size)}" fill="none" stroke="${rng() > 0.5 ? gold : palette[2]}" stroke-width="${number(1.5 + rng() * 1.5)}" opacity=".72"/>`
      );
    } else if (kind === 1) {
      const points = [
        [px, py - size],
        [px + size * 0.78, py],
        [px, py + size],
        [px - size * 0.78, py]
      ].map(([x, y]) => `${number(x)},${number(y)}`).join(" ");
      add(
        `<polygon points="${points}" fill="${lineMode ? "none" : (rng() > 0.5 ? gold : accent)}" stroke="${lineMode ? ink : gold}" stroke-width="1.4" opacity="${lineMode ? 0.78 : 0.38}"/>`
      );
    } else if (kind === 2) {
      add(
        lineMode
          ? `<path d="M${number(px - size)} ${number(py + size * 0.45)} Q${number(px)} ${number(py - size * 0.65)} ${number(px + size)} ${number(py + size * 0.45)}" fill="none" stroke="${ink}" stroke-width="1.5" opacity=".8"/>`
          : `<path d="M${number(px - size)} ${number(py + size * 0.45)} Q${number(px)} ${number(py - size * 0.65)} ${number(px + size)} ${number(py + size * 0.45)}" fill="none" stroke="${rng() > 0.4 ? gold : palette[2]}" stroke-width="${number(2 + rng() * 2.5)}" opacity=".48"/>`
      );
    } else if (kind === 3) {
      add(
        lineMode
          ? `<line x1="${number(px - size * 0.7)}" y1="${number(py + size)}" x2="${number(px + size * 0.7)}" y2="${number(py - size)}" stroke="${ink}" stroke-width="1.2" opacity=".7"/>`
          : `<ellipse cx="${number(px)}" cy="${number(py)}" rx="${number(size * 0.3)}" ry="${number(size)}" fill="${gold}" opacity="${number(0.18 + rng() * 0.35)}"/>`
      );
    } else {
      add(
        lineMode
          ? `<circle cx="${number(px)}" cy="${number(py)}" r="${number(1.5 + rng() * 2)}" fill="${ink}" opacity=".65"/>`
          : `<circle cx="${number(px)}" cy="${number(py)}" r="${number(2 + rng() * 3.5)}" fill="${rng() > 0.5 ? gold : palette[2]}" opacity="${number(0.35 + rng() * 0.5)}"/>`
      );
    }
  }

  let guard = 0;
  while (shapes.length < budget && guard < budget * 3) {
    guard += 1;
    const angle = rng() * Math.PI * 2;
    const radius = 0.12 + rng() * 0.42;
    const px = cx + Math.cos(angle) * width * radius;
    const py = cy + Math.sin(angle) * height * radius;
    const length = 10 + rng() * 46;
    if (lineMode) {
      add(
        `<path d="M${number(px - length)} ${number(py)} q${number(length / 2)} ${number((rng() - 0.5) * 24)} ${number(length)} 0" fill="none" stroke="${ink}" stroke-width="${number(0.8 + rng() * 1.2)}" opacity=".68"/>`
      );
    } else {
      add(
        `<path d="M${number(px - length)} ${number(py)} q${number(length / 2)} ${number((rng() - 0.5) * 24)} ${number(length)} 0" fill="none" stroke="${rng() > 0.4 ? gold : palette[2]}" stroke-width="${number(1 + rng() * 1.8)}" opacity="${number(0.2 + rng() * 0.35)}"/>`
      );
    }
  }

  return shapes.slice(0, budget);
}

function makeSvg(item, kind, shapeBudget) {
  const palette = PALETTES[item.palette % PALETTES.length];
  const rng = mulberry32(
    [...item.id].reduce((sum, char) => sum + char.charCodeAt(0), 0) +
      item.primitiveBudget * 17 +
      (kind === "line" ? 977 : 431)
  );
  const lineMode = kind === "line";
  const shapes = makeShapes(item.motif, shapeBudget, rng, lineMode, palette);
  const background = lineMode
    ? `
      <rect width="${WIDTH}" height="${HEIGHT}" fill="#f2ead8"/>
      <rect x="18" y="18" width="${WIDTH - 36}" height="${HEIGHT - 36}" fill="none" stroke="#c9b48b" stroke-width="2"/>
      <path d="M70 893 C340 856 574 933 807 890 C1040 847 1270 910 1530 868" fill="none" stroke="#d8c7a6" stroke-width="2"/>
    `
    : `
      <defs>
        <radialGradient id="bg" cx="50%" cy="42%" r="72%">
          <stop offset="0" stop-color="${palette[1]}"/>
          <stop offset=".66" stop-color="${palette[0]}"/>
          <stop offset="1" stop-color="#090e0d"/>
        </radialGradient>
        <radialGradient id="glow" cx="50%" cy="48%" r="48%">
          <stop offset="0" stop-color="${palette[2]}" stop-opacity=".24"/>
          <stop offset="1" stop-color="${palette[2]}" stop-opacity="0"/>
        </radialGradient>
      </defs>
      <rect width="${WIDTH}" height="${HEIGHT}" fill="url(#bg)"/>
      <ellipse cx="800" cy="520" rx="600" ry="430" fill="url(#glow)"/>
      <ellipse cx="800" cy="818" rx="410" ry="58" fill="#000" opacity=".25"/>
    `;
  const title = `${item.title} · ${lineMode ? "线图" : "文物图像"}`;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}" viewBox="0 0 ${WIDTH} ${HEIGHT}" role="img" aria-labelledby="title desc">
  <title id="title">${svgEscape(title)}</title>
  <desc id="desc">${svgEscape(item.description)}</desc>
  ${background}
  ${shapes.join("\n  ")}
</svg>
`;
}

function makeItem(base, variant, dataset) {
  const suffix = variant === null ? "" : `-${variant + 1}`;
  const copyLabel = variant === null ? "" : `（第${variant + 1}号摹本）`;
  const id = `${base.id}${suffix}`;
  const budget = base.primitiveBudget;
  return {
    ...base,
    id,
    title: `${base.title}${copyLabel}`,
    accession: `${base.accession}${suffix ? `·${suffix.slice(1)}` : ""}`,
    description: variant === null ? base.description : `${base.description} 本件为同一类馆藏的第${variant + 1}号记录，纹样与器形细节略有差异。`,
    primitiveBudget: budget,
    dataset
  };
}

async function writeDataset(dataset, items, version, generatedAt) {
  const output = path.join(ROOT, "public", "data", dataset);
  await rm(output, { recursive: true, force: true });
  await mkdir(path.join(output, "items"), { recursive: true });
  await mkdir(path.join(output, "media"), { recursive: true });

  const fragments = [];
  let totalPrimitives = 0;
  for (const item of items) {
    const heroBudget = item.primitiveBudget === 0
      ? 0
      : Math.max(1, item.primitiveBudget - Math.max(1, Math.floor(item.primitiveBudget * 0.31)));
    const lineBudget = item.primitiveBudget - heroBudget;
    totalPrimitives += item.primitiveBudget;
    const heroFile = `${item.id}-hero.svg`;
    const lineFile = `${item.id}-line.svg`;
    await writeFile(path.join(output, "media", heroFile), makeSvg(item, "hero", heroBudget), "utf8");
    await writeFile(path.join(output, "media", lineFile), makeSvg(item, "line", lineBudget), "utf8");
    fragments.push({
      id: item.id,
      title: item.title,
      description: item.description,
      eraTags: item.eraTags,
      accession: item.accession,
      primitiveCount: item.primitiveBudget,
      hero: {
        src: `media/${heroFile}?v=${version}`,
        width: WIDTH,
        height: HEIGHT,
        alt: `${item.title}高清文物图像，包含${heroBudget}个纹样图元`
      },
      lineArt: {
        src: `media/${lineFile}?v=${version}`,
        width: WIDTH,
        height: HEIGHT,
        alt: `${item.title}线图，包含${lineBudget}个线描图元`
      }
    });
  }

  const index = {
    schema: 1,
    dataset,
    version,
    generatedAt,
    totalExhibits: fragments.length,
    totalPrimitives,
    first: fragments[0],
    items: fragments.map((item) => ({
      id: item.id,
      title: item.title,
      fragment: `items/${item.id}.json?v=${version}`
    }))
  };

  await writeFile(path.join(output, "index.json"), `${JSON.stringify(index)}\n`, "utf8");
  for (const item of fragments) {
    await writeFile(path.join(output, "items", `${item.id}.json`), `${JSON.stringify(item)}\n`, "utf8");
  }
  return { index, totalPrimitives, bytes: JSON.stringify(index).length };
}

async function main() {
  const source = JSON.parse(await readFile(path.join(ROOT, "content", "curation.json"), "utf8"));
  if (!Array.isArray(source.items) || source.items.length !== 20) {
    throw new Error("curation.json must contain exactly 20 base exhibits");
  }
  const baseItems = source.items.map((item) => makeItem(item, null, "base"));
  const scaleItems = source.items.flatMap((item) => [0, 1, 2].map((variant) => makeItem(item, variant, "scale")));
  const totalPrimitiveBudget = baseItems.reduce((sum, item) => sum + item.primitiveBudget, 0);
  if (totalPrimitiveBudget !== 3200) {
    throw new Error(`Base primitive budget must be 3200, got ${totalPrimitiveBudget}`);
  }
  const sourceHash = createHash("sha256")
    .update(JSON.stringify(source))
    .update(MOTIFS.join(","))
    .digest("hex")
    .slice(0, 10);
  const generatedAt = new Date().toISOString();
  const base = await writeDataset("base", baseItems, `base-${sourceHash}`, generatedAt);
  const scale = await writeDataset("scale", scaleItems, `scale-${sourceHash}`, generatedAt);
  if (base.totalPrimitives !== 3200 || scale.totalPrimitives !== 9600) {
    throw new Error(`Unexpected primitive totals: base=${base.totalPrimitives}, scale=${scale.totalPrimitives}`);
  }
  console.log(
    `Generated base=${base.index.totalExhibits}/${base.totalPrimitives} primitives, ` +
      `scale=${scale.index.totalExhibits}/${scale.totalPrimitives} primitives, version=${sourceHash}`
  );
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
