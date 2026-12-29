import { SCENARIOS, type ScenarioSpec } from "./scenarios";
import { SCENARIOS_PART2 } from "./scenarios_part2";
import { SCENARIOS_PART3 } from "./scenarios_part3";
import { SCENARIOS_PART4 } from "./scenarios_part4";
import { SCENARIOS_PART5 } from "./scenarios_part5";
import { SCENARIOS_PART6 } from "./scenarios_part6";
import { SCENARIOS_PART7 } from "./scenarios_part7";
import { SCENARIOS_PART8 } from "./scenarios_part8";
import { SCENARIOS_PART9 } from "./scenarios_part9";

export type ScenarioCategory = "all" | "brochure" | "manual" | "finance" | "certificate" | "legal_med";

const RAW_SCENARIOS: ScenarioSpec[] = [
  ...SCENARIOS,
  ...SCENARIOS_PART2,
  ...SCENARIOS_PART3,
  ...SCENARIOS_PART4,
  ...SCENARIOS_PART5,
  ...SCENARIOS_PART6,
  ...SCENARIOS_PART7,
  ...SCENARIOS_PART8,
  ...SCENARIOS_PART9,
];

const PRIORITY_SLUGS = [
  "translate-brochure",
  "translate-large-pdf",
  "translate-technical-manual",
  "translate-legal-document",
  "translate-diploma",
  "translate-medical-record",
  "translate-bank-statement",
  "translate-scanned-document",
  "translate-sds",
  "translate-research-paper",
] as const;

export const HERO_FEATURED_SLUGS = [
  "translate-brochure",
  "translate-large-pdf",
  "translate-technical-manual",
  "translate-legal-document",
  "translate-diploma",
] as const;

export const SCENARIO_CATEGORY_MAP: Record<string, Exclude<ScenarioCategory, "all">> = {
  "translate-brochure": "brochure",
  "translate-technical-manual": "manual",
  "translate-large-pdf": "manual",
  "translate-sds": "manual",
  "translate-bank-statement": "finance",
  "translate-diploma": "certificate",
  "translate-research-paper": "certificate",
  "translate-legal-document": "legal_med",
  "translate-scanned-document": "legal_med",
  "translate-medical-record": "legal_med",
};

export const ALL_SCENARIOS: ScenarioSpec[] = [
  ...PRIORITY_SLUGS.map((slug) => RAW_SCENARIOS.find((s) => s.slug === slug)).filter(
    (s): s is ScenarioSpec => Boolean(s)
  ),
  ...RAW_SCENARIOS.filter((s) => !(PRIORITY_SLUGS as readonly string[]).includes(s.slug)),
];

export function getScenarioBySlug(slug: string): ScenarioSpec | undefined {
  return ALL_SCENARIOS.find((s) => s.slug === slug);
}

export type { ScenarioSpec };
