// The two reading panes own their tabs and scroll positions. Linked citations
// open the corresponding section of the same manuscript in the other pane.
const wordSections=['权利要求','说明书','附图'];
let wordSection=wordSections.includes(params.get('section'))?params.get('section'):'权利要求';
let wordView=null;
const wordCache=new Map();
const wordPositions=new Map();
const sameWord=(a,b)=>!!a && !!b && a.scope===b.scope && a.id===b.id && a.path===b.path;
const wordKey=file=>JSON.stringify([file.scope,file.id,file.path]);
function wordURL(action,file,extra={}){
  return endpoint(action,{scope:file.scope,id:file.id,path:file.path,...extra});
}
function cachedWord(file){
  const key=wordKey(file);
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
  const key=wordKey(file);
  if(!wordPositions.has(key))wordPositions.set(key,new Map());
  const positions=wordPositions.get(key);
  const drawing=positions.get('附图');
  wordView={file,data,tabs,body,dataParts,hasDrawingMedia,positions,
    figure:drawing?.figure??0,zoom:drawing?.zoom??1,filter:positions.get('权利要求')?.filter??'all',
    version:0,linkVersion:0,labels:new Map()};
  showWordSection(wordSection);
}
function saveWordPosition(view){
  if(!view?.section)return;
  const scroll=view.drawing?.scroll || view.body.closest('.panel');
  view.positions.set(view.section,{top:scroll.scrollTop,left:scroll.scrollLeft,
    filter:view.filter,figure:view.figure,zoom:view.zoom});
}
function showWordSection(section){
  const view=wordView;
  if(!view)return;
  saveWordPosition(view);
  view.version++;
  view.drawing?.observer.disconnect();
  view.drawing=null;
  view.section=section;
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
  const position=view.positions.get(section);
  const scroll=view.drawing?.scroll || panel;
  scroll.scrollTop=position?.top??0;
  scroll.scrollLeft=position?.left??0;
  if(view.drawing)updateFigureSelection(view,Math.min(view.figure,view.data.figures.length-1));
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
  if(panel){
    const tabs=panel.querySelector('.word-sections');
    const offset=tabs?.offsetHeight??0;
    panel.scrollTop+=target.getBoundingClientRect().top-panel.getBoundingClientRect().top-offset-10;
  }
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
    const {labels,notice,version}=await labelPromise(view,image);
    const matches=[];
    for(const label of labels){
      if(view.dataParts.has(label.key) && !matches.some(other=>overlappingLabels(label,other)))matches.push(label);
    }
    return {image,labels:matches,notice,version};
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
  const reset=command(tools,Math.round(view.zoom*100)+'%',()=>zoomDrawing(view,1));reset.setAttribute('aria-label','复位附图缩放');
  const increase=command(tools,'+',()=>zoomDrawing(view,view.zoom*1.2));increase.setAttribute('aria-label','放大附图');
  const mark=command(tools,'在图中框选',()=>startDrawingBox(view));
  mark.hidden=true;
  const stop=command(tools,'取消查找',()=>{
    view.linkVersion++;
    stop.hidden=true;
    el('msg').textContent='已取消查找标号。';
  });
  stop.hidden=true;
  const help=node('span','滚轮浏览 · Ctrl + 滚轮缩放','drawing-help');
  tools.append(help);
  scroll.style.setProperty('--drawing-zoom',view.zoom);
  const drawing={scroll,select,previous,next,reset,mark,stop,cards:[],lastCitation:null,selected:null};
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
    card.append(header);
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
    drawing.cards.push({card,stages,loaded:null});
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
function placeDrawingBox(element,box){
  for(const [style,value] of Object.entries({left:box.x,top:box.y,width:box.w,height:box.h})){
    element.style[style]=100*value+'%';
  }
}
function renderDrawingBoxes(view,index,results){
  const drawing=view.drawing, item=drawing.cards[index], figure=view.data.figures[index];
  for(const {image,labels} of results){
    const {stage}=item.stages.get(image);
    stage.querySelectorAll('.drawing-label').forEach(box=>box.remove());
    for(const label of labels){
      const hot=command(stage,'',()=>openLinked(view,{section:'说明书',kind:'part',key:label.key,
        figure:figure.key,paragraph:drawing.selected?.key===label.key && drawing.selected.figure===figure.key
          ?drawing.selected.paragraph:undefined}));
      hot.className='drawing-label';hot.dataset.key=label.key;
      hot.setAttribute('aria-label','附图标号 '+label.key+'，定位正文');
      hot.title='定位正文标号 '+label.key;
      placeDrawingBox(hot,label);
    }
  }
}
function loadDrawingCard(view,index){
  const drawing=view.drawing, item=drawing.cards[index], figure=view.data.figures[index];
  if(item.loaded)return item.loaded;
  for(const [image,{img}] of item.stages)img.src=wordURL('word-image',view.file,{image});
  item.loaded=figureLabels(view,figure).then(results=>{
    if(view!==wordView || view.drawing!==drawing)return results;
    const notice=results.find(r=>r.notice)?.notice;
    if(notice)item.card.append(node('p',notice,'muted drawing-notice'));
    renderDrawingBoxes(view,index,results);
    return results;
  }).catch(error=>{
    item.loaded=null;throw error;
  });
  return item.loaded;
}
function showBoxAction(view,index,target,redraw=false){
  const {mark}=view.drawing;
  view.drawing.markTarget={index,key:target.key,paragraph:target.paragraph,redraw};
  mark.textContent=redraw?'重新框选':'在图中框选';
  mark.hidden=false;
}
async function refreshBoxLabels(view,image,label){
  const cached=await labelPromise(view,image);
  view.labels.set(image,Promise.resolve({...cached,labels:[label,...cached.labels.filter(item=>item.key!==label.key)]}));
  const drawing=view.drawing;
  if(view!==wordView || !drawing)return;
  for(const [index,item] of drawing.cards.entries()){
    if(!item.loaded || !item.stages.has(image))continue;
    await item.loaded;
    const results=await figureLabels(view,view.data.figures[index]);
    if(view!==wordView || drawing!==view.drawing)return;
    renderDrawingBoxes(view,index,results);
  }
}
function rectangleBetween(first,last){
  return {x:Math.min(first.x,last.x),y:Math.min(first.y,last.y),
    w:Math.abs(last.x-first.x),h:Math.abs(last.y-first.y)};
}
function positionOnImage(event,element){
  const box=element.getBoundingClientRect(), clamp=value=>Math.max(0,Math.min(1,value));
  return {x:clamp((event.clientX-box.left)/box.width),y:clamp((event.clientY-box.top)/box.height)};
}
async function startDrawingBox(view){
  const drawing=view.drawing;
  if(drawing.cancelMark){drawing.cancelMark();return;}
  const target=drawing.markTarget;
  if(!target)return;
  const {key,paragraph}=target;
  const index=target.redraw?target.index:view.figure;
  const figure=view.data.figures[index];
  if(!figure.images.length)throw new Error('请选择有原图的附图。');
  goToFigure(view,index);
  const results=await loadDrawingCard(view,index);
  if(view!==wordView || drawing!==view.drawing || target!==drawing.markTarget)return;
  await Promise.all([...drawing.cards[index].stages.values()].map(({img})=>img.decode()));
  if(view!==wordView || drawing!==view.drawing || target!==drawing.markTarget)return;
  const layers=[];
  drawing.mark.textContent='取消框选';
  el('msg').textContent='在 '+figure.label+' 中拖动鼠标框住标号 '+key+'。';
  drawing.cancelMark=()=>{
    layers.forEach(layer=>layer.remove());
    drawing.cancelMark=null;
    drawing.mark.textContent=target.redraw?'重新框选':'在图中框选';
    el('msg').textContent='';
  };
  for(const {image,version} of results){
    const {stage}=drawing.cards[index].stages.get(image);
    const layer=node('div','','drawing-selection-layer');
    layer.tabIndex=0;
    layer.setAttribute('aria-label','拖动框选标号 '+key);
    const preview=node('div','','drawing-selection-box');
    preview.hidden=true;layer.append(preview);
    let start=null;
    layer.onkeydown=event=>{
      if(event.key==='Escape'){drawing.cancelMark?.();drawing.mark.focus();}
    };
    layer.onpointerdown=event=>{
      if(event.button!==0 || start)return;
      event.preventDefault();
      layer.focus({preventScroll:true});
      layer.setPointerCapture(event.pointerId);
      start=positionOnImage(event,layer);
      placeDrawingBox(preview,rectangleBetween(start,start));
      preview.hidden=false;
    };
    layer.onpointermove=event=>{
      if(start && layer.hasPointerCapture(event.pointerId)){
        placeDrawingBox(preview,rectangleBetween(start,positionOnImage(event,layer)));
      }
    };
    layer.onpointercancel=()=>{start=null;preview.hidden=true;};
    layer.onpointerup=async event=>{
      if(!start || !layer.hasPointerCapture(event.pointerId))return;
      const box=rectangleBetween(start,positionOnImage(event,layer));
      start=null;
      if(box.w*layer.clientWidth<5 || box.h*layer.clientHeight<5){preview.hidden=true;return;}
      drawing.cancelMark();
      drawing.mark.disabled=true;
      try{
        const {label}=await json(wordURL('word-label-box',view.file,{image}),bodyOptions({version,key,...box}));
        updates?.postMessage({wordBox:{file:view.file,image,label}});
        await refreshBoxLabels(view,image,label);
        if(view!==wordView || drawing!==view.drawing || target!==drawing.markTarget)return;
        drawing.selected={key,figure:view.data.figures[index].key,paragraph};
        const saved=[...stage.querySelectorAll('.drawing-label')].find(hot=>hot.dataset.key===key);
        saved?.classList.add('jump-target');
        showBoxAction(view,index,target,true);
        el('msg').textContent='标号框已保存。';
      }catch(error){
        if(view===wordView && drawing===view.drawing)message(error);
      }finally{drawing.mark.disabled=false;}
    };
    stage.append(layer);layers.push(layer);
  }
  layers[0]?.focus({preventScroll:true});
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
  drawing.cancelMark?.();
  drawing.markTarget=null;
  drawing.mark.hidden=true;
  drawing.stop.hidden=true;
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
  const keys=[...new Set([...preferred,...related,visible,...figures.map(f=>f.key)])]
    .filter(key=>figures[indices.get(key)]?.images.length);
  const active=()=>view===wordView && drawing===view.drawing && request===view.linkVersion;
  drawing.stop.hidden=false;
  try{
    for(const [offset,key] of keys.entries()){
      if(!active())return;
      const index=indices.get(key);
      el('msg').textContent=`正在查找标号 ${target.key}（${offset+1}/${keys.length} 图）…`;
      const results=await figureLabels(view,figures[index]).catch(()=>[]);
      if(!active())return;
      const hit=results.flatMap(result=>result.labels).find(label=>label.key===target.key);
      if(!hit)continue;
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
      if(hit.manual)showBoxAction(view,index,target,true);
      el('msg').textContent='';
      return;
    }
    const citation=preferred[0] || related[0];
    if(citation && active()){
      const index=indices.get(citation);
      drawing.lastCitation={key:citation,paragraph:target.paragraph};
      goToFigure(view,index);
      showBoxAction(view,index,target);
      el('msg').textContent='已定位到 '+figures[index].label+'。可在原图中框选标号 '+target.key+'。';
    }else if(active()){
      showBoxAction(view,view.figure,target);
      el('msg').textContent='未识别到标号 '+target.key+'。可切到含此标号的图后框选。';
    }
  }finally{
    if(active())drawing.stop.hidden=true;
  }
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
