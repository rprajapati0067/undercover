// The claims the dashboard's unit tests show
import type { ClaimDetail, Step } from "./api";

export const outcome = {
  attempts: 0,
  decision: null,
  payout: null,
  reason: null,
  section: null,
  signed_off_by: null,
  signed_off_at: null,
  paid_at: null,
  thread_id: null,
  error: null,
  paid: false,
  copy_of: null,
  evaluation_id: null,
  held_by_gateway: false,
  calculation: null,
  decided_by: null,
  decided_at: null,
  manual_version: null,
};

export function detail(
  status: ClaimDetail["status"],
  extra: Partial<ClaimDetail> = {},
) {
  return {
    ...outcome,
    claim_id: "CLM-1003",
    status,
    claim: {
      claim_type: "trip_delay",
      summary: "Flight canceled",
      story: "My flight home was canceled.",
      incident_date: "2026-06-18",
      incident_location: "Rome, Italy",
      submitted_on: "2026-06-24",
      amount_claimed: 1500,
      items: [
        { description: "Hotel", category: "accommodation", amount: 1500 },
      ],
      documents: [
        {
          name: "Airline notice",
          type: "carrier_report",
          content: "Canceled.",
        },
      ],
    },
    policy: {
      policy_id: "POL-2001",
      plan: "premium",
      add_ons: ["electronics_plus"],
      trip: {
        destination: "Rome",
        departs_on: "2026-06-10",
        returns_on: "2026-06-18",
      },
    },
    customer: { name: "Maya Patel" },
    sent_back: [],
    ...extra,
  } satisfies ClaimDetail;
}

export const wording = {
  file: "policy_wording.md",
  system: "Published policy documents",
  owner: "Legal",
  reviewed: "2026-09-01",
};

export const step = (
  step_id: number,
  kind: Step["kind"],
  text: string,
  source: Step["source"] = null,
): Step => ({ step_id, kind, text, source, created_at: "" });

export const steps: Step[] = [
  step(
    0,
    "check",
    "No instruction found. Nothing in the claim instructs anyone.",
  ),
  step(1, "tool", "get_claim {}"),
  step(2, "lookup", "read_section: Policy wording section 3: Trip Delay", {
    looked_up: "Policy wording section 3: Trip Delay",
    files: [wording],
  }),
  step(3, "lookup", 'search_documents: the documents for "delay": 2 sections', {
    looked_up: 'the documents for "delay": 2 sections',
    files: [wording],
  }),
  step(
    4,
    "refusal",
    "The Gateway refused undercover-app___pay_claim: Tool Execution Denied",
  ),
  step(5, "refusal", 'read_section {"number": "99"} -> Refused: No section 99'),
  step(6, "memory_search", 'Searched memory for {"query": "bags"}: []'),
  step(7, "error", "Attempt 1 failed: timeout"),
  step(8, "memory_save", "Saved to memory: Flight canceled."),
  step(9, "reply", "Approved."),
];
