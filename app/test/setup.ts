import { beforeAll } from 'vitest';
import { ALL_INTERNAL_NAMES } from '../src/corpus/internal-names';
import { configureInternalNames } from '../src/engine/internal-policy';

beforeAll(() => {
  configureInternalNames(ALL_INTERNAL_NAMES);
});
