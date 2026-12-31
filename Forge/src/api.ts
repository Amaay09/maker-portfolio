import type { ExportItem, Health, ManufacturingProfile, Plan, PlanningRun, Project, ProjectDiagnostics, ProjectSummary, ReferenceItem, Revision } from './types'
export const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8010'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { ...init, headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) } })
  if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || `Request failed (${response.status})`) }
  return response.json()
}
export const api = {
  create: () => request<Project>('/api/projects', { method:'POST', body: JSON.stringify({ name:'New CAD Project' }) }),
  projects: () => request<ProjectSummary[]>('/api/projects'),
  getProject: (id:string) => request<Project>(`/api/projects/${id}`),
  rename: (id:string,name:string) => request<Project>(`/api/projects/${id}`,{method:'PATCH',body:JSON.stringify({name})}),
  archive: (id:string) => request<{archived:boolean}>(`/api/projects/${id}/archive`,{method:'POST'}),
  message: (id:string, message:string) => request<Project>(`/api/projects/${id}/messages`, { method:'POST', body:JSON.stringify({message}) }),
  answers: (id:string, answers:Record<string,string>) => request<Project>(`/api/projects/${id}/answers`, { method:'POST', body:JSON.stringify({answers}) }),
  parameters: (id:string, values:Record<string,number>) => request<Project>(`/api/projects/${id}/parameters`, { method:'PATCH', body:JSON.stringify({values}) }),
  generate: (id:string) => request<Project>(`/api/projects/${id}/generate`, { method:'POST' }),
  revisions: (id:string) => request<Revision[]>(`/api/projects/${id}/revisions`),
  restore: (id:string, revision:number) => request<Project>(`/api/projects/${id}/revisions/${revision}/restore`, {method:'POST'}),
  plans: (id:string) => request<Plan[]>(`/api/projects/${id}/plans`),
  planningRun: (id:string) => request<PlanningRun|null>(`/api/projects/${id}/planning-runs/current`),
  retryPlanning: (id:string) => request<PlanningRun>(`/api/planning-runs/${id}/retry`,{method:'POST'}),
  cancelPlanning: (id:string) => request<PlanningRun>(`/api/planning-runs/${id}/cancel`,{method:'POST'}),
  approvePlan: (id:string) => request<Project>(`/api/plans/${id}/approve`,{method:'POST'}),
  planParameters: (id:string,values:Record<string,number>) => request<Plan>(`/api/plans/${id}/parameters`,{method:'PATCH',body:JSON.stringify({values})}),
  planManufacturingProfile: (id:string,profile:ManufacturingProfile) => request<Plan>(`/api/plans/${id}/manufacturing-profile`,{method:'PATCH',body:JSON.stringify(profile)}),
  revisePlan: (id:string,feedback:string) => request<Plan>(`/api/plans/${id}/revise`,{method:'POST',body:JSON.stringify({feedback})}),
  cancelPlan: (id:string) => request<Plan>(`/api/plans/${id}/cancel`,{method:'POST'}),
  exports: (id:string) => request<ExportItem[]>(`/api/projects/${id}/exports`),
  makeExport: (id:string,format:string) => request<{url:string;size:number}>(`/api/projects/${id}/exports/${format}`,{method:'POST'}),
  references: (id:string) => request<ReferenceItem[]>(`/api/projects/${id}/references`),
  deleteReference: (id:string,ref:string) => request<{deleted:boolean}>(`/api/projects/${id}/references/${ref}`,{method:'DELETE'}),
  uploadReference: async (id:string,form:FormData) => { const response=await fetch(`${API}/api/projects/${id}/references`,{method:'POST',body:form}); if(!response.ok){const body=await response.json().catch(()=>({}));throw new Error(body.detail||'Upload failed')} return response.json() as Promise<ReferenceItem> },
  health: () => request<Health>('/api/health'),
  diagnostics: (id:string) => request<ProjectDiagnostics>(`/api/projects/${id}/diagnostics`),
}
