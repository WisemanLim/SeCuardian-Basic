import client from "./client";

export interface SetupStatus {
  has_supervisor: boolean;
  completed: boolean;
}

export async function getSetupStatus(): Promise<SetupStatus> {
  const { data } = await client.get<SetupStatus>("/setup/status");
  return data;
}

// 위저드는 로그인 상태를 저장하지 않으므로 Supervisor 생성 직후 받은 토큰을 직접 전달한다.
// 토큰이 비어 있으면 client 인터셉터가 저장된 로그인 토큰을 사용한다.
function withToken(token: string) {
  return token ? { headers: { Authorization: `Bearer ${token}` } } : undefined;
}

export async function createSupervisor(payload: {
  user_id: string;
  username: string;
  password: string;
  email?: string;
}): Promise<void> {
  await client.post("/setup/supervisor", payload);
}

export async function saveLlmProvider(token: string, payload: {
  orchestrator_model: string;
  domain_agent_model: string;
  ollama_base_url: string;
  ollama_model: string;
  fallback_enabled: boolean;
}): Promise<void> {
  await client.put("/setup/llm-provider", payload, withToken(token));
}

export async function createAdmin(token: string, payload: {
  user_id: string;
  username: string;
  password: string;
  email?: string;
}): Promise<void> {
  await client.post("/setup/admin", payload, withToken(token));
}

export async function createUser(token: string, payload: {
  user_id: string;
  username: string;
  password: string;
  email?: string;
  role?: string;
}): Promise<void> {
  await client.post("/setup/user", payload, withToken(token));
}

export async function completeSetup(token: string): Promise<void> {
  await client.post("/setup/complete", undefined, withToken(token));
}
