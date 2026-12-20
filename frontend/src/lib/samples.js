import demo from '../../../app/demo.txt?raw';
import eight from '../demo-eight.txt?raw';
import base from '../demo-base.txt?raw';

export const samples = {
  eight: ['八卡示例', 'XidLens-8GPU-demo.txt', eight],
  base: ['八卡基准', 'XidLens-8GPU-base.txt', base],
  three: ['三卡示例', 'XidLens-demo.txt', demo],
};

export function sampleFile(key) {
  const [, name, content] = samples[key];
  return new File([content], name, { type: 'text/plain' });
}
