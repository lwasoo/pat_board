// The two reading panes own their tabs and scroll positions. Linked citations
// open the corresponding section of the same manuscript in the other pane.
const wordSections=['权利要求','说明书','附图'];
let wordSection=wordSections.includes(params.get('section'))?params.get('section'):'权利要求';
let wordView=null;
const wordCache=new Map();
const sameWord=(a,b)=>!!a && !!b && a.scope===b.scope && a.id===b.id && a.path===b.path;
function wordURL(action,file,extra={}){
  return endpoint(action,{scope:file.scope,id:file.id,path:file.path,...extra});
}
function cachedWord(file){
  const key=JSON.stringify([file.scope,file.id,file.path]);
  if(!wordCache.has(key)){
    wordCache.set(key,json(wordURL('word-reader',file)).catch(error=>{
      wordCache.delete(key);throw error;
    }));
  }
  return wordCache.get(key);
}
async function manuscriptView(file,ticket){
  const data=await cachedWord(file);
  if(ticket!==generation)return;
  const tabs=node('nav','','word-sections');
  tabs.setAttribute('aria-label','Word 文档分节');
  const body=node('div','','manuscript-body');
  el('content').replaceChildren(tabs,body);
  const dataParts=new Set();
  for(const p of [...data.description,...data.claims.flatMap(c=>c.paragraphs)]){
    for(const [,kind,key] of p.segments)if(kind==='part')dataParts.add(key);
  }
  const hasDrawingMedia=data.figures.some(f=>f.images.length);
  wordView={file,data,tabs,body,dataParts,hasDrawingMedia,figure:0,filter:'all',version:0,labels:new Map()};
  showWordSection(wordSection);
}
function showWordSection(section,highlight=''){
  const view=wordView;
  if(!view)return;
  view.version++;
  wordSection=section;
  const url=new URL(location.href);
  url.searchParams.set('section',section);
  history.replaceState(null,'',url);
  el('msg').textContent='';
  view.tabs.replaceChildren();
  for(const name of wordSections){
    const button=command(view.tabs,name,()=>showWordSection(name));
    if(name===section)button.setAttribute('aria-current','page');
  }
  view.body.replaceChildren();
  if(section==='权利要求')claimView(view);
  else if(section==='说明书')descriptionView(view);
  else drawingView(view,highlight);
  view.body.closest('.panel').scrollTop=0;
}
function textParagraph(view,p){
  const line=node('p','','word-paragraph');
  line.id='word-p-'+p.id;
  if(p.label)line.append(node('span',p.label,'paragraph-label'),' ');
  for(const [text,kind,key] of p.segments){
    if(!kind || !view.hasDrawingMedia){line.append(text);continue;}
    const button=command(line,text,()=>openLinked(view,{section:'附图',kind,key,figures:p.figures,paragraph:p.id}));
    button.className='word-ref';
    button.dataset.kind=kind;button.dataset.key=key;
    button.title=kind==='figure'?'定位到附图':'在附图中查找标号 '+key;
  }
  return line;
}
function claimView(view){
  const {claims}=view.data;
  if(!claims.length){view.body.textContent='未识别到权利要求。';return;}
  const options=node('nav','','claim-filters'), paper=node('article','','paper word-paper');
  options.setAttribute('aria-label','筛选权利要求');
  view.body.append(options,paper);
  const labels={all:'全部',independent:'独立权利要求',dependent:'从属权利要求',canceled:'已取消'};
  for(const kind of Object.keys(labels)){
    const count=kind==='all'?claims.length:claims.filter(c=>c.kind===kind).length;
    if(!count)continue;
    const button=command(options,labels[kind]+' '+count,()=>{
      view.filter=kind;showWordSection('权利要求');
    });
    if(kind===view.filter)button.setAttribute('aria-pressed','true');
  }
  for(const claim of claims){
    if(view.filter!=='all' && view.filter!==claim.kind)continue;
    const card=node('section','','claim '+claim.kind);
    card.id='claim-'+claim.number;
    const title=node('h3','权利要求 '+claim.number);
    title.append(' ',node('span',labels[claim.kind],'badge'));
    card.append(title);
    if(claim.dependencies.length){
      const dep=node('p','引用 ','claim-dependencies');
      for(const number of claim.dependencies){
        const label=command(dep,String(number),()=>{
          view.filter='all';showWordSection('权利要求');locate(el('claim-'+number));
        });
        label.className='word-ref';label.title='定位到权利要求 '+number;
      }
      card.append(dep);
    }
    card.append(...claim.paragraphs.map(p=>textParagraph(view,p)));
    paper.append(card);
  }
}
function descriptionView(view){
  const paper=node('article','','paper word-paper');
  for(const p of view.data.description)paper.append(textParagraph(view,p));
  view.body.append(view.data.description.length?paper:node('p','未识别到说明书正文。'));
}
function locate(target){
  if(!target)return;
  const panel=target.closest('.panel');
  if(panel)panel.scrollTop+=target.getBoundingClientRect().top-panel.getBoundingClientRect().top-24;
  target.classList.remove('jump-target');
  void target.offsetWidth;
  target.classList.add('jump-target');
}
function labelPromise(view,image){
  if(!view.labels.has(image)){
    view.labels.set(image,json(wordURL('word-labels',view.file,{image})).catch(error=>{
      view.labels.delete(image);throw error;
    }));
  }
  return view.labels.get(image);
}
async function figureLabels(view,figure){
  return Promise.all(figure.images.map(async image=>({image,...await labelPromise(view,image)})));
}
function drawingView(view,highlight){
  const {figures}=view.data;
  if(!figures.length){view.body.textContent='这份 Word 中没有可预览的附图。';return;}
  const figure=figures[view.figure], version=view.version;
  const tools=node('div','','controls image-tools'), box=node('div','','drawing-images');
  const select=node('select');
  select.setAttribute('aria-label','选择附图');
  figures.forEach((f,i)=>select.add(new Option(f.label,String(i),false,i===view.figure)));
  function go(index){view.figure=index;showWordSection('附图');}
  command(tools,'上一图',()=>go(view.figure-1)).disabled=view.figure===0;
  tools.append(select);
  select.onchange=()=>go(Number(select.value));
  command(tools,'下一图',()=>go(view.figure+1)).disabled=view.figure===figures.length-1;
  command(tools,'定位正文',()=>openLinked(view,{section:'说明书',kind:'figure',key:figure.key}));
  view.body.append(tools,box);
  if(!figure.images.length){
    box.textContent='这张附图没有浏览器可显示的 Word 图片。';return;
  }
  const images=new Map();
  for(const image of figure.images){
    const stage=node('div','','drawing-image');
    const img=node('img');img.alt=figure.label;img.src=wordURL('word-image',view.file,{image});
    stage.append(img);box.append(stage);images.set(image,stage);
  }
  figureLabels(view,figure).then(results=>{
    if(view!==wordView || view.version!==version)return;
    const notice=results.find(r=>r.notice)?.notice;
    if(notice)box.append(node('p',notice,'muted'));
    for(const result of results){
      const stage=images.get(result.image);
      for(const label of result.labels){
        if(!view.dataParts.has(label.key))continue;
        const hot=command(stage,label.key,()=>openLinked(view,{section:'说明书',kind:'part',key:label.key,figure:figure.key}));
        hot.className='drawing-label';hot.dataset.key=label.key;
        hot.setAttribute('aria-label','附图标号 '+label.key+'，定位正文');
        hot.title='定位正文标号 '+label.key;
        for(const [style,value] of Object.entries({left:label.x,top:label.y,width:label.w,height:label.h})){
          hot.style[style]=100*value+'%';
        }
      }
    }
    if(highlight){
      const label=[...box.querySelectorAll('.drawing-label')].find(b=>b.dataset.key===highlight);
      if(label){
        const img=label.parentElement.querySelector('img');
        if(img.complete)locate(label);
        else img.addEventListener('load',()=>locate(label),{once:true});
      }
    }
  }).catch(error=>{if(view===wordView && view.version===version)message(error);});
}
function otherPane(){
  if(mode==='pane')return parent.document.body.classList.contains('single')?null:parent.wordNavigation;
  if(mode==='window')return null;
  return body.classList.contains('single')?null:frame.contentWindow?.wordNavigation;
}
async function openLinked(view,target){
  const partner=otherPane();
  const recipient=partner?.ready()?partner:window.wordNavigation;
  await recipient.open(view.file,target);
}
function locateText(view,target){
  const candidates=view.data.description.map(p=>({p,section:'说明书'}));
  candidates.push(...view.data.claims.flatMap(c=>c.paragraphs.map(p=>({p,section:'权利要求'}))));
  const hits=candidates.filter(({p})=>target.kind==='figure'?p.figures.includes(target.key):
    p.segments.some(([,kind,key])=>kind==='part' && key===target.key));
  const hit=hits.find(({p})=>target.figure && p.figures.includes(target.figure)) || hits[0];
  if(!hit){showWordSection('说明书');el('msg').textContent='这份 Word 中未找到相应正文。';return;}
  view.filter='all';
  showWordSection(hit.section);
  const row=el('word-p-'+hit.p.id);
  locate(row);
  row?.querySelectorAll('.word-ref').forEach(b=>{
    if(b.dataset.key===target.key && b.dataset.kind===target.kind)b.classList.add('selected-ref');
  });
}
async function locateDrawing(view,target){
  const figures=view.data.figures;
  if(target.kind==='figure'){
    const i=figures.findIndex(f=>f.key===target.key);
    if(i>=0){view.figure=i;showWordSection('附图');}
    return;
  }
  showWordSection('附图');
  const version=view.version;
  const nearby=view.data.description.filter(p=>p.id<target.paragraph && p.figures.length).slice(-3).reverse();
  const keys=new Set([...target.figures,...nearby.flatMap(p=>p.figures),figures[view.figure]?.key,...figures.map(f=>f.key)]);
  el('msg').textContent='正在本机附图中查找标号 '+target.key+'…';
  for(const key of keys){
    if(view!==wordView || version!==view.version)return;
    const i=figures.findIndex(f=>f.key===key);
    if(i<0 || !figures[i].images.length)continue;
    const results=await figureLabels(view,figures[i]);
    if(view!==wordView || version!==view.version)return;
    const notice=results.find(result=>result.notice)?.notice;
    if(notice){el('msg').textContent=notice;return;}
    if(results.some(result=>result.labels.some(label=>label.key===target.key))){
      view.figure=i;showWordSection('附图',target.key);return;
    }
  }
  el('msg').textContent='未识别到标号 '+target.key+'，可通过图号查看原图。';
}
window.wordNavigation={
  ready:()=>!!drafts,
  async open(file,target){
    if(!sameWord(wordView?.file,file)){
      if(sameWord(drafts?.main,file))tab='一年期定稿';
      else if(sameWord(drafts?.prior,file))tab='前案原文';
      else return;
      wordSection=target.section;
      await render();
    }
    const view=wordView;
    if(!view || !sameWord(view.file,file))return;
    if(target.section==='附图')await locateDrawing(view,target);
    else locateText(view,target);
  }
};
