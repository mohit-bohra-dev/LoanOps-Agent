export interface CitationItem {
  id: number;
  source: string;
  snippet: string;
}

export interface ToolCallItem {
  name: string;
  args: Record<string, unknown>;
  result_summary: string;
  latency_ms?: number;
  is_error?: boolean;
}

export interface EscalationItem {
  category: "safety" | "complaint_or_regulatory" | "legal_status" | "fraud" | "identity";
  reason: string;
}

export type ChatMode = "auto" | "plan" | "analyze";
export type ChatArm = "default" | "graph" | "direct_mcp";

export interface PriceRates {
  input_per_1m: number | null;
  output_per_1m: number | null;
}

export interface TurnMetrics {
  arm: string;
  mode: string;
  elapsed_ms: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  tool_round_trips: number;
  graph_query_count: number;
  tools_used: string[];
  mcp_server_ids: string[];
  estimated_cost_usd: number | null;
  cost_status: "computed" | "unavailable";
  usage_status: "available" | "unavailable";
}

export interface AgentTurnOutput {
  answer: string;
  citations: CitationItem[];
  tool_calls: ToolCallItem[];
  requires_human_approval: boolean;
  confidence: number;
  refusal: string | null;
  escalation: EscalationItem | null;
  token_usage?: Record<string, number>;
  model?: string | null;
  metrics?: TurnMetrics | null;
}
