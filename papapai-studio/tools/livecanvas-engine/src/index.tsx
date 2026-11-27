import React from 'react';
import {AbsoluteFill,Composition,Img,interpolate,registerRoot,staticFile,useCurrentFrame} from 'remotion';
type Props={motion:'push'|'pan',width:number,height:number};
const Scene:React.FC<Props>=({motion})=>{const f=useCurrentFrame();const progress=interpolate(f,[0,60],[0,1],{extrapolateLeft:'clamp',extrapolateRight:'clamp'});const scale=motion==='push'?1.02+progress*.06:1.08;const x=motion==='pan'?-1.5+progress*3:0;return <AbsoluteFill style={{overflow:'hidden',background:'#222'}}><AbsoluteFill style={{transform:`translateX(${x}%) scale(${scale})`}}><Img src={staticFile('scene.jpg')} style={{width:'100%',height:'100%',objectFit:'cover'}}/></AbsoluteFill></AbsoluteFill>};
registerRoot(()=> <Composition id="StandeeLive" component={Scene} width={1080} height={1440} fps={30} durationInFrames={90} defaultProps={{motion:'push',width:1080,height:1440}} calculateMetadata={({props})=>({width:props.width,height:props.height})}/>);
