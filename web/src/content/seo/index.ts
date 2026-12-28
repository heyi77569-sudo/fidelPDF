import { SCENARIOS, type ScenarioSpec } from "./scenarios";
import { SCENARIOS_PART2 } from "./scenarios_part2";
import { SCENARIOS_PART3 } from "./scenarios_part3";
import { SCENARIOS_PART4 } from "./scenarios_part4";
import { SCENARIOS_PART5 } from "./scenarios_part5";
import { SCENARIOS_PART6 } from "./scenarios_part6";
import { SCENARIOS_PART7 } from "./scenarios_part7";

export const ALL_SCENARIOS: ScenarioSpec[] = [
  ...SCENARIOS,
  ...SCENARIOS_PART2,
  ...SCENARIOS_PART3,
  ...SCENARIOS_PART4,
  ...SCENARIOS_PART5,
  ...SCENARIOS_PART6,
  ...SCENARIOS_PART7,
];

export function getScenarioBySlug(slug: string): ScenarioSpec | undefined {
  return ALL_SCENARIOS.find((s) => s.slug === slug);
}

export type { ScenarioSpec };
