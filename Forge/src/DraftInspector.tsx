import { Box, CircleAlert, RotateCcw, Settings2 } from 'lucide-react'
import type { Project, Revision, Spec } from './types'

export function DraftInspector({project,spec,draft,tab,revisions,busy,change,restore}:{
  project:Project|null;spec:Spec|null;draft:boolean;tab:string;revisions:Revision[];busy:boolean;
  change:(key:string,value:number)=>void;restore:(revision:number)=>void
}){
  if(!spec) return <div className="inspect-body"><div className="nothing"><Settings2/><b>No design parameters yet</b><p>Complete the deterministic requirements check to create editable controls.</p></div></div>
  return <div className="inspect-body">
    {tab==='parameters'?<>
      {draft&&<div className="draft-notice"><b>Draft parameters</b><span>Changes rerun preflight without Gemini. Approval is still required.</span></div>}
      <div className="section-label">DIMENSIONS <span>millimetres</span></div>
      {Object.entries(spec.parameters).map(([key,p])=><label className="parameter" key={`${key}-${p.value}`}>
        <div><span>{p.label}</span><small>{p.min}–{p.max} {p.unit}</small></div>
        <div className="input-unit"><input aria-label={`${p.label} value in ${p.unit}`} disabled={busy} type="number" min={p.min} max={p.max} step="0.1" defaultValue={p.value} onBlur={event=>Number(event.target.value)!==p.value&&change(key,Number(event.target.value))}/><span>{p.unit}</span></div>
        <input aria-label={`${p.label} slider`} disabled={busy} type="range" min={p.min} max={p.max} step={(p.max-p.min)/100} defaultValue={p.value} onPointerUp={event=>change(key,Number(event.currentTarget.value))}/>
      </label>)}
      <div className="notes"><div className="section-label">ASSUMPTIONS</div>{spec.assumptions.map(value=><p key={value}><i/> {value}</p>)}{spec.warnings.map(value=><p className="warning" key={value}><CircleAlert/> {value}</p>)}</div>
    </>:tab==='features'?<div className="feature-list">{spec.features.map((feature,index)=><div key={feature.id}><span>{String(index+1).padStart(2,'0')}</span><div><b>{feature.id.replaceAll('_',' ')}</b><small>{feature.operation}{feature.inputs.length?` · ${feature.inputs.join(', ')}`:''}</small></div></div>)}</div>
    :<div className="history">{revisions.map(revision=><div key={revision.revision}><div><b>Revision {revision.revision}</b><span>{revision.summary}</span><small>{new Date(revision.created_at).toLocaleString()}</small></div>{revision.revision!==project?.spec?.revision&&<button aria-label={`Restore revision ${revision.revision}`} title="Restore" onClick={()=>restore(revision.revision)}><RotateCcw/></button>}</div>)}</div>}
  </div>
}
