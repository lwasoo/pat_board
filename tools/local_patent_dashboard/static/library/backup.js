const backupDialog=familyElement('dialog');
backupDialog.setAttribute('aria-labelledby','backupTitle');
backupDialog.innerHTML=`
  <h2 id="backupTitle">备份与恢复</h2>
  <p>备份包含台账、费用、标签、手工标号框和全部归档文件。</p>
  <p><a class="btn" href="/api/backup" download>下载完整备份</a></p>
  <label for="backupFile">恢复时选择看板生成的备份 ZIP</label>
  <input type="file" id="backupFile" accept=".zip">
  <p>确认后将切换为备份中的档案。看板会保留恢复前的整个数据目录。</p>
  <p id="backupStatus" role="status"></p>
  <footer><button id="backupClose">关闭</button><button id="backupConfirm" class="primary" disabled>恢复此备份</button></footer>`;
document.body.append(backupDialog);

const backupFile=el('backupFile'),backupStatus=el('backupStatus'),backupConfirm=el('backupConfirm'),backupClose=el('backupClose');
let backupToken, backupRequest;
let restoring=false;

function discardBackupPreview() {
  backupRequest?.abort();
  backupRequest=null;
  const token=backupToken;
  backupToken=null;
  backupConfirm.disabled=true;
  if(token)json('/api/backup?action=cancel',bodyOptions({token})).catch(()=>{});
}

el('backup').onclick=()=>{
  backupFile.value='';
  backupStatus.textContent='';
  backupDialog.showModal();
};
backupClose.onclick=()=>backupDialog.close();
backupDialog.oncancel=event=>{if(restoring)event.preventDefault();};
backupDialog.onclose=discardBackupPreview;
backupFile.onchange=async()=>{
  discardBackupPreview();
  const file=backupFile.files[0];
  if(!file){backupStatus.textContent='';return;}
  if(!/\.zip$/i.test(file.name) || file.size>8*1024**3){
    backupStatus.textContent='请选择 8 GiB 以内的备份 ZIP。';
    return;
  }
  const request=new AbortController();
  backupRequest=request;
  backupStatus.textContent='正在检查备份…';
  try{
    const result=await json('/api/backup?action=preview',{method:'POST',body:file,signal:request.signal});
    if(backupRequest!==request)return;
    backupToken=result.token;
    backupStatus.textContent=`备份包含 ${result.families} 个家族、${result.patents} 件专利、${result.readingItems} 件文献、${result.fees} 条费用和 ${result.attachments} 个附件。`;
    backupConfirm.disabled=false;
  }catch(error){
    if(backupRequest===request)backupStatus.textContent=error.message;
  }
};
backupConfirm.onclick=async()=>{
  if(!backupToken)return;
  restoring=backupFile.disabled=backupClose.disabled=backupConfirm.disabled=true;
  backupStatus.textContent='正在恢复档案…';
  try{
    const {previous,dataVersion}=await json('/api/backup?action=restore',bodyOptions({token:backupToken}));
    dataVersionMeta.content=dataVersion;
    backupToken=null;backupFile.value='';
    backupStatus.textContent='恢复完成。原数据保存在程序旁的 '+previous+' 目录。';
    selected=null;
    section='members';
    history.replaceState(null,'','/');
    el('search').value='';
    await load().catch(message);
    el('msg').textContent=backupStatus.textContent;
  }catch(error){
    backupStatus.textContent=error.message;
  }finally{
    restoring=backupFile.disabled=backupClose.disabled=false;
    backupConfirm.disabled=!backupToken;
  }
};
