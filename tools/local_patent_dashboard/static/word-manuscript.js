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
  wordView={file,data,tabs,body,dataParts,hasDrawingMedia,figure:0,zoom:1,filter:'all',version:0,linkVersion:0,labels:new Map()};
  showWordSection(wordSection);
}
function showWordSection(section){
  const view=wordView;
  if(!view)return;
  view.version++;
  view.drawing?.observer.disconnect();
  view.drawing=null;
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
  else drawingView(view);
  const panel=view.body.closest('.panel');
  panel.classList.toggle('drawing-panel',section==='附图' && !!view.drawing);
  panel.scrollTop=0;
  if(view.drawing)goToFigure(view,view.figure);
}
function textParagraph(view,p){
  const line=node('p','','word-paragraph');
  line.id='word-p-'+p.id;
  if(p.label)line.append(node('span',p.label,'paragraph-label'),' ');
  const sentenceEnd=/[。；;！？!?\n]|\.(?=\s)/;
  let preceding=[];
  for(const [i,[text,kind,key]] of p.segments.entries()){
    if(!kind || !view.hasDrawingMedia){
      line.append(text);
      if(sentenceEnd.test(text))preceding=[];
      continue;
    }
    if(kind==='figure')preceding.unshift(key);
    const following=[];
    if(kind==='part'){
      for(const [t,k,f] of p.segments.slice(i+1)){
        if(k==='figure')following.push(f);
        else if(!k && sentenceEnd.test(t))break;
      }
    }
    const cited=[...new Set([...preceding,...following])];
    const figures=cited.length?cited:p.figures;
    const button=command(line,text,()=>openLinked(view,{section:'附图',kind,key,figures,paragraph:p.id}));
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
  const panel=target.closest('.drawing-scroll,.panel');
  if(panel)panel.scrollTop+=target.getBoundingClientRect().top-panel.getBoundingClientRect().top-10;
  if(panel?.classList.contains('drawing-scroll')){
    const targetBox=target.getBoundingClientRect(), panelBox=panel.getBoundingClientRect();
    if(targetBox.left<panelBox.left || targetBox.right>panelBox.right){
      panel.scrollLeft+=targetBox.left-panelBox.left-panel.clientWidth/2;
    }
  }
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
function overlappingLabels(a,b){
  const w=Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x);
  const h=Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y);
  return w>0 && h>0 && w*h>=0.6*Math.min(a.w*a.h,b.w*b.h);
}
async function figureLabels(view,figure){
  return Promise.all(figure.images.map(async image=>{
    const {labels,notice}=await labelPromise(view,image);
    const matches=[];
    for(const label of labels){
      if(view.dataParts.has(label.key) && !matches.some(other=>overlappingLabels(label,other)))matches.push(label);
    }
    return {image,labels:matches,notice};
  }));
}
function drawingView(view){
  const {figures,imageSizes=[]}=view.data;
  if(!figures.length){view.body.textContent='这份 Word 中没有可预览的附图。';return;}
  const tools=node('div','','controls image-tools'), scroll=node('div','','drawing-scroll');
  scroll.setAttribute('role','region');scroll.setAttribute('aria-label','附图滚动区域');scroll.tabIndex=0;
  const select=node('select');select.setAttribute('aria-label','选择附图');
  figures.forEach((f,i)=>select.add(new Option(f.label,String(i))));
  const previous=command(tools,'上一图',()=>goToFigure(view,view.figure-1));
  tools.append(select);
  const next=command(tools,'下一图',()=>goToFigure(view,view.figure+1));
  select.onchange=()=>goToFigure(view,Number(select.value));
  const out=command(tools,'−',()=>zoomDrawing(view,view.zoom/1.2));out.setAttribute('aria-label','缩小附图');
  const reset=command(tools,'100%',()=>zoomDrawing(view,1));reset.setAttribute('aria-label','复位附图缩放');
  const increase=command(tools,'+',()=>zoomDrawing(view,view.zoom*1.2));increase.setAttribute('aria-label','放大附图');
  const help=node('span','滚轮浏览 · Ctrl + 滚轮缩放','drawing-help');
  tools.append(help);
  scroll.style.setProperty('--drawing-zoom',view.zoom);
  const drawing={scroll,select,previous,next,reset,cards:[],lastCitation:null,selected:null};
  view.drawing=drawing;
  drawing.observer=new IntersectionObserver(entries=>{
    for(const entry of entries){
      if(!entry.isIntersecting)continue;
      drawing.observer.unobserve(entry.target);
      const index=Number(entry.target.dataset.index);
      loadDrawingCard(view,index).catch(error=>{
        if(drawing===view.drawing && view===wordView)message(error);
      });
    }
  },{root:scroll,rootMargin:'100px 0px'});
  figures.forEach((figure,index)=>{
    const card=node('article','','drawing-card');
    card.dataset.index=String(index);
    const header=node('div','','drawing-heading');
    const cite=()=>openLinked(view,{section:'说明书',kind:'figure',key:figure.key,
      paragraph:drawing.lastCitation?.key===figure.key?drawing.lastCitation.paragraph:undefined});
    const caption=command(header,figure.label,cite);
    caption.className='drawing-caption';
    const back=command(header,'定位正文',cite);
    back.className='drawing-back';
    const labels=node('div','','drawing-chips');
    labels.hidden=true;
    header.append(labels);card.append(header);
    const stages=new Map(), images=node('div','','drawing-images');
    for(const image of figure.images){
      const stage=node('div','','drawing-image'), link=command(stage,'',cite);
      link.className='drawing-image-link';
      link.setAttribute('aria-label',figure.label+'，定位正文');link.title='点击附图定位正文';
      const img=node('img');img.alt=figure.label;
      const size=imageSizes[image];
      if(size?.every(n=>Number.isInteger(n) && n>0)){
        [img.width,img.height]=size;
      }else img.className='unknown-size';
      img.decoding='async';
      link.append(img);images.append(stage);stages.set(image,{stage,img});
    }
    if(!figure.images.length)images.textContent='这张附图没有可预览的 Word 图片。';
    card.append(images);
    drawing.cards.push({card,labels,stages,loaded:null});
    scroll.append(card);drawing.observer.observe(card);
  });
  let queued=false;
  scroll.addEventListener('scroll',()=>{
    if(queued)return;
    queued=true;
    requestAnimationFrame(()=>{
      queued=false;
      if(view.drawing!==drawing || drawing.requestedTop===scroll.scrollTop)return;
      drawing.requestedTop=null;
      const at=scroll.scrollTop+scroll.clientHeight/3;
      const atEnd=scroll.scrollTop>0 && scroll.scrollTop+scroll.clientHeight>=scroll.scrollHeight-2;
      const index=atEnd?drawing.cards.length-1:drawing.cards.findLastIndex(item=>item.card.offsetTop<=at);
      updateFigureSelection(view,Math.max(0,index));
    });
  });
  scroll.addEventListener('wheel',event=>{
    if(!event.ctrlKey || event.deltaY===0)return;
    event.preventDefault();
    zoomDrawing(view,view.zoom*(event.deltaY<0?1.12:1/1.12),event);
  },{passive:false});
  view.body.append(tools,scroll);
}

function updateFigureSelection(view,index){
  const {select,previous,next}=view.drawing;
  view.figure=index;
  select.value=String(index);
  previous.disabled=index===0;
  next.disabled=index===view.data.figures.length-1;
}
function goToFigure(view,index){
  const drawing=view.drawing;
  const item=drawing?.cards[index];
  if(!item)return;
  updateFigureSelection(view,index);
  drawing.scroll.scrollTop=item.card.offsetTop;
  drawing.requestedTop=drawing.scroll.scrollTop;
}
function zoomDrawing(view,next,event){
  const {scroll,reset,cards}=view.drawing;
  const zoom=Math.max(0.5,Math.min(next,4));
  if(zoom===view.zoom)return;
  const box=scroll.getBoundingClientRect();
  const y=event?event.clientY-box.top:scroll.clientHeight/2;
  const x=event?event.clientX-box.left:scroll.clientWidth/2;
  const current=cards.findLast(item=>item.card.offsetTop<=scroll.scrollTop+y) || cards[0];
  const ratio=(scroll.scrollTop+y-current.card.offsetTop)/Math.max(1,current.card.offsetHeight);
  const left=(scroll.scrollLeft+x)*zoom/view.zoom-x;
  view.zoom=zoom;scroll.style.setProperty('--drawing-zoom',zoom);
  scroll.scrollTop=current.card.offsetTop+ratio*current.card.offsetHeight-y;
  scroll.scrollLeft=left;
  reset.textContent=Math.round(zoom*100)+'%';
}
function drawingChip(view,index,key,paragraph){
  const drawing=view.drawing, item=drawing.cards[index], figure=view.data.figures[index];
  let chip=[...item.labels.children].find(button=>button.dataset.key===key);
  if(!chip){
    chip=command(item.labels,key,()=>openLinked(view,{section:'说明书',kind:'part',key,figure:figure.key,
      paragraph:chip.returnParagraph}));
    chip.className='drawing-chip';
    chip.dataset.key=key;
    chip.title='定位正文标号 '+key;
    item.labels.hidden=false;
  }
  if(paragraph!==undefined)chip.returnParagraph=paragraph;
  return chip;
}
function loadDrawingCard(view,index){
  const drawing=view.drawing, item=drawing.cards[index], figure=view.data.figures[index];
  if(item.loaded)return item.loaded;
  for(const [image,{img}] of item.stages)img.src=wordURL('word-image',view.file,{image});
  item.loaded=figureLabels(view,figure).then(results=>{
    if(view!==wordView || view.drawing!==drawing)return results;
    const notice=results.find(r=>r.notice)?.notice;
    if(notice)item.card.append(node('p',notice,'muted drawing-notice'));
    for(const {image,labels} of results){
      const {stage}=item.stages.get(image);
      for(const label of labels){
        const hot=command(stage,label.key,()=>openLinked(view,{section:'说明书',kind:'part',key:label.key,
          figure:figure.key,paragraph:drawing.selected?.key===label.key && drawing.selected.figure===figure.key
            ?drawing.selected.paragraph:undefined}));
        hot.className='drawing-label';hot.dataset.key=label.key;
        hot.setAttribute('aria-label','附图标号 '+label.key+'，定位正文');
        hot.title='定位正文标号 '+label.key;
        for(const [style,value] of Object.entries({left:label.x,top:label.y,width:label.w,height:label.h})){
          hot.style[style]=100*value+'%';
        }
        drawingChip(view,index,label.key);
      }
    }
    return results;
  }).catch(error=>{
    item.loaded=null;throw error;
  });
  return item.loaded;
}
function otherPane(){
  if(mode==='pane')return parent.document.body.classList.contains('single')?null:parent.wordNavigation;
  if(mode==='window')return null;
  return body.classList.contains('single')?null:frame.contentWindow?.wordNavigation;
}
async function openLinked(view,target){
  const partner=otherPane();
  if(partner && await partner.open(view.file,target))return;
  if(!await window.wordNavigation.open(view.file,target))message(new Error('当前 Word 已切换，请重试。'));
}
function locateText(view,target){
  const candidates=view.data.description.map(p=>({p,section:'说明书'}));
  candidates.push(...view.data.claims.flatMap(c=>c.paragraphs.map(p=>({p,section:'权利要求'}))));
  const hits=candidates.filter(({p})=>target.kind==='figure'?p.figures.includes(target.key):
    p.segments.some(([,kind,key])=>kind==='part' && key===target.key));
  const hit=hits.find(({p})=>p.id===target.paragraph) ||
    hits.find(({p})=>target.figure && p.figures.includes(target.figure)) ||
    hits.find(({p})=>p.segments.some(([,kind,key])=>kind===target.kind && key===target.key)) || hits[0];
  if(!hit){el('msg').textContent='这份 Word 中未找到相应正文。';return;}
  view.filter='all';
  showWordSection(hit.section);
  const row=el('word-p-'+hit.p.id);
  locate(row);
  row?.querySelectorAll('.word-ref').forEach(b=>{
    if(b.dataset.key===target.key && b.dataset.kind===target.kind)b.classList.add('selected-ref');
  });
}
async function locateDrawing(view,target){
  if(!view.drawing)showWordSection('附图');
  const drawing=view.drawing;
  const {figures}=view.data;
  if(!drawing)return;
  const indices=new Map(figures.map((f,i)=>[f.key,i]));
  const request=++view.linkVersion;
  drawing.scroll.querySelectorAll('.jump-target,.selected-ref').forEach(item=>item.classList.remove('jump-target','selected-ref'));
  drawing.selected=null;
  el('msg').textContent='';
  if(target.kind==='figure'){
    const index=indices.get(target.key);
    if(index!==undefined){
      drawing.lastCitation={key:target.key,paragraph:target.paragraph};
      goToFigure(view,index);
    }
    return;
  }
  const direct=target.figures.filter(key=>figures[indices.get(key)]?.images.length);
  const mentions=view.data.description.filter(p=>p.figures.length && p.segments.some(([,kind,key])=>kind==='part' && key===target.key));
  mentions.sort((a,b)=>Math.abs(a.id-target.paragraph)-Math.abs(b.id-target.paragraph));
  const related=mentions.flatMap(p=>p.figures).filter(key=>figures[indices.get(key)]?.images.length);
  const visible=figures[view.figure]?.key;
  const preferred=direct.includes(visible)?[visible,...direct]:direct;
  const keys=new Set(preferred.length?preferred:[...related,visible,...figures.map(f=>f.key)]);
  el('msg').textContent='正在附图中查找标号 '+target.key+'…';
  const active=()=>view===wordView && drawing===view.drawing && request===view.linkVersion;
  for(const key of keys){
    const index=indices.get(key);
    if(index===undefined || !figures[index].images.length)continue;
    const results=await figureLabels(view,figures[index]);
    if(!active())return;
    if(results.some(result=>result.notice))break;
    if(!results.some(result=>result.labels.some(label=>label.key===target.key)))continue;
    drawing.selected={key:target.key,figure:key,paragraph:target.paragraph};
    drawing.lastCitation={key,paragraph:target.paragraph};
    goToFigure(view,index);
    await loadDrawingCard(view,index);
    if(!active())return;
    const label=[...drawing.cards[index].card.querySelectorAll('.drawing-label')].find(b=>b.dataset.key===target.key);
    if(label){
      const img=label.parentElement.querySelector('img');
      await img.decode().catch(()=>{});
      if(!active())return;
      const viewport=drawing.scroll.getBoundingClientRect(), position=label.getBoundingClientRect();
      if(position.top<viewport.top || position.bottom>viewport.bottom || position.right>viewport.right){
        locate(label);
      }else label.classList.add('jump-target');
    }
    drawingChip(view,index,target.key,target.paragraph).classList.add('selected-ref');
    el('msg').textContent='';
    return;
  }
  const citation=direct[0] || related[0];
  if(citation && active()){
    const index=indices.get(citation);
    drawing.lastCitation={key:citation,paragraph:target.paragraph};
    goToFigure(view,index);
    drawingChip(view,index,target.key,target.paragraph).classList.add('selected-ref');
    el('msg').textContent='已定位到正文引用的 '+figures[index].label+'，可用标号 '+target.key+' 返回原段。';
  }else if(active())el('msg').textContent='这份 Word 的附图中未识别到标号 '+target.key+'。';
}
window.wordNavigation={
  async open(file,target){
    if(!sameWord(wordView?.file,file)){
      if(sameWord(drafts?.main,file))tab='一年期定稿';
      else if(sameWord(drafts?.prior,file))tab='前案原文';
      else return false;
      wordSection=target.section;
      await render();
    }
    const view=wordView;
    if(!view || !sameWord(view.file,file))return false;
    if(target.section==='附图')await locateDrawing(view,target);
    else locateText(view,target);
    return true;
  }
};
