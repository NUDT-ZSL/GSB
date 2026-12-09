import { generateCorpus, writeCorpusIndex } from "../src/corpus.js";

async function main(): Promise<void> {
  const baseline = await generateCorpus("baseline");
  const scale3 = await generateCorpus("scale3");
  await writeCorpusIndex([baseline, scale3]);
  console.log(
    `generated baseline=${baseline.fragments.length} scale3=${scale3.fragments.length}`,
  );
}

await main();
