const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? '';

export interface UserInput {
  meds: string[];
  schedule: string[];
  age: number;
  gender: 'M' | 'F';
  conditions?: string[];
}

export interface DrugSearchResult {
  query: string;
  results: string[];
}

export interface ContextSource {
  title: string;
  source: string;
  url: string | null;
  section_type: string;
  publication_year: string;
}

export interface MedicationDetail {
  name: string;
  schedule: string;
  found_in_database: boolean;
  has_detailed_info: boolean;
}

export interface AdviceResponse {
  advice: string;
  advice_source: 'llm' | 'fallback';
  missing_configuration: string[];
  medications_processed: number;
  medications_found: number;
  successful_scrapes: number;
  pubmed_articles: number;
  context_sources: ContextSource[];
  drug_interactions_found: number;
  interaction_warnings: number;
  processing_time: string;
  patient_age: number;
  patient_gender: string;
  medications_detail: MedicationDetail[];
  advice_format: string;
}

export type Severity = 'minor' | 'moderate' | 'major' | 'severe' | 'contraindicated';

export interface CheckedDrug {
  name: string;
  generic_name: string | null;
  found_in_database: boolean;
  ingredients: string[];
}

export interface InteractionResult {
  medications: string[];
  severity: Severity;
  category: string;
  description: string;
  mechanism: string;
  clinical_significance: string;
  risk_factors: string[];
  monitoring_required: string[];
  management_strategy: string;
}

export interface InteractionResponse {
  data: InteractionResult[];
  checked: CheckedDrug[];
  known_interactions: number;
}

export interface SystemStats {
  timestamp: string;
  api_version: string;
  services: {
    vector_search?: { total_documents?: number };
    drug_database?: { total_drugs?: number };
    knowledge_graph?: { drug_nodes?: number; known_interactions?: number };
    llm_client?: { model?: string };
  };
}

class ApiClient {
  constructor(private readonly baseUrl: string = API_BASE_URL) {}

  private async request<T>(endpoint: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`${this.baseUrl}${endpoint}`, init);
    if (!response.ok) {
      throw new Error(`API error: ${response.status} ${response.statusText}`);
    }
    return response.json();
  }

  get<T>(endpoint: string): Promise<T> {
    // No custom headers here: they would turn every GET into a CORS preflight.
    return this.request<T>(endpoint, { method: 'GET' });
  }

  post<T>(endpoint: string, data: unknown): Promise<T> {
    return this.request<T>(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
  }

  searchDrugs(query: string, limit: number = 10): Promise<DrugSearchResult> {
    const params = new URLSearchParams({ query, limit: limit.toString() });
    return this.get<DrugSearchResult>(`/search_drugs?${params}`);
  }

  getMedicationAdvice(userInput: UserInput): Promise<AdviceResponse> {
    return this.post<AdviceResponse>('/advise', userInput);
  }

  checkDrugInteractions(medications: string[]): Promise<InteractionResponse> {
    return this.post<InteractionResponse>('/drug_interactions', { medications });
  }

  getStats(): Promise<SystemStats> {
    return this.get<SystemStats>('/stats');
  }
}

export const apiClient = new ApiClient();
