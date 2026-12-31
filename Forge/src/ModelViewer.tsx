import { Suspense, useEffect } from 'react'
import { Canvas, useLoader, useThree } from '@react-three/fiber'
import { Bounds, Center, ContactShadows, GizmoHelper, GizmoViewport, Grid, Html, OrbitControls, OrthographicCamera, PerspectiveCamera, useBounds } from '@react-three/drei'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import { Vector3 } from 'three'

function Model({ url, wireframe }: {url:string;wireframe:boolean}) {
  const geometry = useLoader(STLLoader, url)
  geometry.computeVertexNormals()
  geometry.computeBoundingBox()
  const size = geometry.boundingBox?.getSize(new Vector3()) || new Vector3(100,100,100)
  return <Center><mesh geometry={geometry} castShadow receiveShadow rotation={[-Math.PI/2,0,0]}>
    <meshStandardMaterial color="#d9ff43" roughness={.46} metalness={.08} wireframe={wireframe}/>
  </mesh><ContactShadows opacity={.35} scale={Math.max(size.x,size.y,size.z)*2} blur={2.2}/></Center>
}

function CameraTools(){
  const {camera}=useThree()
  const zoom=(factor:number)=>{camera.position.multiplyScalar(factor);camera.updateProjectionMatrix()}
  const reset=()=>{camera.position.set(120,90,120);camera.lookAt(0,0,0);camera.updateProjectionMatrix()}
  return <Html fullscreen><div className="camera-tools"><button aria-label="Zoom in" onClick={()=>zoom(.8)} title="Zoom in">＋</button><button aria-label="Zoom out" onClick={()=>zoom(1.25)} title="Zoom out">−</button><button aria-label="Reset camera to home view" onClick={reset} title="Home view">⌂</button></div></Html>
}

function ViewCommand({command}:{command:string}){
 const {camera}=useThree()
 const bounds=useBounds()
 useEffect(()=>{const action=command.split(':')[0];const d=160;const positions:Record<string,[number,number,number]>={home:[120,90,120],front:[0,-d,0],back:[0,d,0],left:[-d,0,0],right:[d,0,0],top:[0,0,d],bottom:[0,0,-d]};if(action==='fit'){bounds.refresh().clip().fit();return}if(positions[action]){camera.position.set(...positions[action]);camera.lookAt(0,0,0);camera.updateProjectionMatrix();requestAnimationFrame(()=>bounds.refresh().clip().fit())}},[command,camera,bounds])
 return null
}

export function ModelViewer({ url, wireframe=false, grid=true, command='', perspective=true }: {url?:string;wireframe?:boolean;grid?:boolean;command?:string;perspective?:boolean}) {
  return <div className="viewer">
    <div className="viewer-tools"><span>{wireframe?'Wireframe · ':''}Drag to orbit · Scroll to zoom</span></div>
    {url ? <Canvas shadows dpr={[1,2]}><color attach="background" args={['#141713']}/><ambientLight intensity={1.2}/><directionalLight position={[80,100,60]} intensity={2.5} castShadow/><PerspectiveCamera makeDefault={perspective} position={[120,90,120]} fov={42}/><OrthographicCamera makeDefault={!perspective} position={[120,90,120]} zoom={4}/><Suspense fallback={null}><Bounds fit clip observe margin={1.35}><Model url={url} wireframe={wireframe}/><ViewCommand command={command}/></Bounds></Suspense>{grid&&<Grid infiniteGrid fadeDistance={400} fadeStrength={5} cellColor="#455044" sectionColor="#657160"/>}<OrbitControls makeDefault/><GizmoHelper alignment="top-right" margin={[78,78]}><GizmoViewport axisColors={['#ef6351','#8bd450','#5aa9ff']} labelColor="white"/></GizmoHelper><CameraTools/></Canvas> : <div className="empty-view"><div className="axis-cube"><i/><i/><i/></div><strong>Your model will appear here</strong><p>Describe a part in the conversation panel to begin.</p></div>}
  </div>
}
