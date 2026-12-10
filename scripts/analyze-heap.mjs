import { readFileSync } from 'node:fs';

const snapshotPath = process.argv[2] || 'artifacts/heap-diagnose/heap-round-20.json';
const targetName = process.argv[3] || '<li>';
const snapshot = JSON.parse(readFileSync(snapshotPath, 'utf8'));
const meta = snapshot.snapshot.meta;
const nodeFields = meta.node_fields;
const edgeFields = meta.edge_fields;
const nodeStride = nodeFields.length;
const edgeStride = edgeFields.length;
const nodeCount = snapshot.nodes.length / nodeStride;
const nodeTypes = meta.node_types[0];
const edgeTypes = meta.edge_types[0];
const nameIndex = nodeFields.indexOf('name');
const typeIndex = nodeFields.indexOf('type');
const edgeCountIndex = nodeFields.indexOf('edge_count');
const edgeTypeIndex = edgeFields.indexOf('type');
const edgeNameIndex = edgeFields.indexOf('name_or_index');
const edgeToIndex = edgeFields.indexOf('to_node');

const nodeName = (node) => snapshot.strings[snapshot.nodes[node * nodeStride + nameIndex]] || '';
const nodeType = (node) => nodeTypes[snapshot.nodes[node * nodeStride + typeIndex]];

const incoming = Array.from({ length: nodeCount }, () => []);
let edgeCursor = 0;
for (let node = 0; node < nodeCount; node += 1) {
  const edgeCount = snapshot.nodes[node * nodeStride + edgeCountIndex];
  for (let edge = 0; edge < edgeCount; edge += 1) {
    const edgeType = edgeTypes[snapshot.edges[edgeCursor + edgeTypeIndex]];
    const nameOrIndex = snapshot.edges[edgeCursor + edgeNameIndex];
    const targetArrayIndex = snapshot.edges[edgeCursor + edgeToIndex];
    const target = targetArrayIndex / nodeStride;
    const label = edgeType === 'element' || edgeType === 'property' || edgeType === 'internal' || edgeType === 'hidden'
      ? (Number.isInteger(nameOrIndex) ? String(nameOrIndex) : snapshot.strings[nameOrIndex] ?? String(nameOrIndex))
      : String(nameOrIndex);
    incoming[target].push({ from: node, edgeType, label });
    edgeCursor += edgeStride;
  }
}

console.log('nodes', nodeCount, 'edges parsed', edgeCursor / edgeStride, 'synthetic roots:');
for (let node = 0; node < nodeCount; node += 1) {
  if (nodeType(node) === 'synthetic') console.log(' -', node, JSON.stringify(nodeName(node)));
}

const targets = [];
for (let node = 0; node < nodeCount; node += 1) {
  if (nodeName(node) === targetName) targets.push(node);
}
console.log('\ntargets', targetName, targets.length, targets.slice(0, 20));

const aggregate = new Map();
for (const target of targets.slice(0, 80)) {
  for (const edge of incoming[target]) {
    const key = `${nodeType(edge.from)} :: ${nodeName(edge.from)} :: ${edge.edgeType} :: ${edge.label}`;
    aggregate.set(key, (aggregate.get(key) || 0) + 1);
  }
}
console.log('\nImmediate incoming aggregate:');
for (const [key, count] of [...aggregate.entries()].sort((a, b) => b[1] - a[1]).slice(0, 80)) {
  console.log(String(count).padStart(4), key.slice(0, 260));
}

function shortestPathToRoot(start) {
  const queue = [{ node: start, path: [] }];
  const visited = new Set([start]);
  while (queue.length) {
    const current = queue.shift();
    if (current.node !== start && (nodeType(current.node) === 'synthetic' || /root|window|global|document/i.test(nodeName(current.node)))) {
      return current.path;
    }
    for (const edge of incoming[current.node] ?? []) {
      if (visited.has(edge.from)) continue;
      visited.add(edge.from);
      queue.push({ node: edge.from, path: [...current.path, { from: edge.from, fromName: nodeName(edge.from), fromType: nodeType(edge.from), edgeType: edge.edgeType, label: edge.label }] });
      if (visited.size > 200000) return current.path;
    }
  }
  return null;
}

for (const target of targets.slice(0, 3)) {
  console.log(`\nPath for target node ${target} name=${nodeName(target)}`);
  const path = shortestPathToRoot(target);
  if (!path) console.log('no path');
  else for (const step of path.slice(0, 30)) {
    console.log(`  <- [${step.edgeType}:${step.label}] ${step.fromType}:${step.from} ${step.fromName.slice(0, 220)}`);
  }
}
