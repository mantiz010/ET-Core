// No form submission, local storage, analytics, or network requests for settings.
const $=id=>document.getElementById(id);
const wait=ms=>new Promise(done=>setTimeout(done,ms));
const encoder=new TextEncoder();
export const kits={signal:"Wi-Fi signal",led:"Desk LED",button:"Push button",door:"Door contact",
  dimmer:"Dimmable LED",rgb:"RGB lamp",dial:"Rotary dial",climate:"Room climate",probe:"Temperature probe",lux:"Light meter"};

async function serial(action,config,show){
  const port=await navigator.serial.requestPort();
  let reader,writer,done=false,opened=false,received="",saved=false,broken=false,pump;
  const send=line=>writer.write(encoder.encode(line+"\n"));
  const found=status=>received.split(/\r?\n/).some(v=>v==="ETKIT/1 "+status);
  try{
    await port.open({baudRate:115200}); opened=true;
    try{await port.setSignals({dataTerminalReady:false,requestToSend:false});}catch{}
    reader=port.readable.getReader();writer=port.writable.getWriter();
    const decoder=new TextDecoder();
    pump=(async()=>{
      try{while(!done){
        const next=await reader.read();if(next.done)break;
        received=(received+decoder.decode(next.value,{stream:true})).slice(-4096);
      }}catch{}finally{broken=true;}
    })();
    show("Checking for ET-Core Starter on this board…");
    for(let i=0;i<18&&!broken&&!found("READY");i++){await send("\nETKIT/1?");await wait(350);}
    if(!found("READY"))return show("Starter did not answer. Install the firmware first and try again. No settings sent.",true);
    received="";
    if(action==="forget"){
      await send("ETKIT/1 FORGET");
      for(let i=0;i<30&&!broken&&!found("CLEARED");i++)await wait(100);
      if(found("CLEARED"))return show("Starter settings cleared. Disconnect USB before changing wiring.");
      return show("Could not confirm removal. Check the board.",true);
    }
    if(action==="set"){
      await send("ETKIT/1 SET "+JSON.stringify(config));
      for(let i=0;i<30&&!broken&&!found("SAVED")&&!found("ERROR");i++)await wait(100);
      if(!found("SAVED"))return show("Settings were not confirmed. Check the board and try again.",true);
      saved=true;
      show("Saved to the board. Waiting for Wi-Fi and Home Assistant…");await wait(2200);
    }
    let wifi=false;
    for(let i=0;i<35&&!broken;i++){
      await send("ETKIT/1 STATUS"); await wait(600);
      if(found("HUB"))return show("Home Assistant answered. Check the ET-Core panel for your device and the Encrypted indicator.");
      if(found("EMPTY"))return show("No starter settings on this board. Save your settings to continue.",true);
      if(found("WIFI")&&!wifi){wifi=true;show("Wi-Fi joined. Waiting for Home Assistant…");}
    }
    if(wifi)return show("Wi-Fi joined. No hub reply yet. Check the ET-Core key, UDP 5560 and network discovery, then check again.",true);
    show((saved?"Saved. ":"")+"No Wi-Fi confirmation yet. Check 2.4 GHz and the password, then retry.",true);
  }catch(e){
    show((saved?"Saved. ":"")+"USB interrupted. Close other serial apps and check the cable, then retry.",true);
  }finally{
    done=true;
    try{await reader?.cancel();await pump;}catch{}
    try{reader?.releaseLock();writer?.releaseLock();}catch{}
    if(opened)try{await port.close();}catch{}
  }
}
export function setupKit(kit,lock){
  const show=(s,error=false)=>{$("kitStatus").textContent=s;$("kitStatus").classList.toggle("error",error);};
  $("kitPanel").hidden=false;
  $("kitTitle").textContent=kits[kit];
  for(const action of ["set","check","forget"])$(action+"Kit").onclick=async()=>{
    const config={kit,ssid:$("ssid").value,pass:$("pass").value,key:$("key").value.trim()};
    if(action==="set"){
      if(!encoder.encode(config.ssid).length||encoder.encode(config.ssid).length>32||/[\u0000\r\n]/.test(config.ssid))return show("Use a Wi-Fi name of 1 to 32 bytes.",true);
      if(encoder.encode(config.pass).length<8||encoder.encode(config.pass).length>63||/[\u0000\r\n]/.test(config.pass))return show("Use a Wi-Fi password of 8 to 63 bytes.",true);
      if(!/^[a-f0-9]{64}$/i.test(config.key))return show("Use the 64 hexadecimal characters from your ET-Core network key.",true);
      if(!$("trustKit").checked)return show("Confirm you trust this board and want to replace its settings.",true);
    }
    if(action==="forget"&&!confirm("Clear the Starter Wi-Fi and ET-Core configuration from this board?"))return;
    if(!lock(true))return;
    try{await serial(action,config,show);}
    catch(e){show(e.name==="NotFoundError"?"No port selected.":"USB unavailable. Try again.",true);}
    finally{$("pass").value=$("key").value="";$("trustKit").checked=false;lock(false);}
  };
}
