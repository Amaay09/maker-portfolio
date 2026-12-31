"use strict";
const $ = id => document.getElementById(id);
function plate() {
  const p = examples.plates[Number($("width").value)];
  const x = 170-p.width, y = 38;
  $("wd").textContent = p.width+" mm";
  $("plate").innerHTML =
    '<rect x="'+x+'" y="38" width="'+2*p.width+'" height="140" fill="#cee7df" stroke="#176b61" stroke-width="2"/>'+
    p.holes.map(([a,b,d])=>'<circle cx="'+(x+2*a)+'" cy="'+(y+2*b)+'" r="'+d+'" fill="white" stroke="#145e55" stroke-width="1.8"/>').join("")+
    '<path d="M'+(x+20)+' 167 V200 M'+(320-x)+' 167 V200 M'+(x+20)+' 196 H'+(320-x)+'" stroke="#294b4b" fill="none"/>'+
    '<text x="170" y="217" font-size="13" text-anchor="middle" fill="#254446">'+(p.width-20)+' mm between centres</text>';
}
const names={land_immediately:"Immediate landing", controlled_descent:"Controlled descent",
  stabilize_and_recover:"Stabilise and recover",terminate_and_deploy_parachute:"Parachute deployment"};
function sky(){
  const [height, choice, scores] = examples.flights.find(x=>x[0]===Number($("alt").value));
  $("ht").textContent = height+" m";
  $("flight").textContent = "Selected · "+names[choice];
  $("bars").innerHTML = Object.entries(scores).map(([k,v])=>
   '<div class="'+(choice===k?"best":"")+'"><span>'+(100*v).toFixed(1)+'%</span>'+names[k]+
   '<i style="width:'+(100*v)+'%"></i></div>').join("");
  $("note").textContent = height<15?"Below 15 m, this model excludes the parachute.":"The parachute is eligible at this altitude.";
}
function permission(){
  const intent=exports.routeCommand($("verb").value+' email to demo@example.invalid subject "Plate" body "Please check the mounting plate."');
  const tier=intent.action==="gmail.send"?3:2;
  const proposal={status:$("ok").checked?"approved":"pending",riskTier:tier,requiresApproval:true};
  const result=exports.evaluateProposal(proposal,$("grant").checked?[{tool:"gmail.create_draft",maximumRiskTier:2}]:[],intent.action);
  $("decision").textContent=(result.allowed?"Allowed in simulation":"Blocked")+" · "+result.reason;
  $("policy").textContent=intent.action+" · tier "+tier;
}
$("width").oninput=plate;
$("alt").oninput=sky;
for(const b of document.querySelectorAll("[data-h]")) b.onclick=()=>{$("alt").value=b.dataset.h;sky();};
for(const input of ["verb","grant","ok"]) $(input).onchange=permission;
plate();sky();permission();
