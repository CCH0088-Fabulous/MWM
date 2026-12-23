'use strict';
// Standalone OOXML workbook with inline text cells and embedded JPEG previews.
const TextureExport = (() => {
  const status = {skipped:'主动跳过', pending:'未标注', partial:'待补理由', complete:'已完成'};
  const num = i => String(i+1).padStart(4,'0');
  function snapshot(files, artist){
    return {
      schema_version:'mwm-texture/1',artist,exported_at:new Date().toISOString(),
      coordinates:'EXIF-oriented original pixels, origin top-left, [x, y, width, height]; right and bottom exclusive.',
      images:files.map((f,i)=>({
        image_id:'img_'+num(i),name:f.name,path:f.path,sha256:f.hash,width:f.width,height:f.height,
        status:f.skipped?'skipped':!f.regions.length?'pending':f.regions.every(r=>r.reason.trim())?'complete':'partial',
        skip_reason:f.skipped?f.skipReason:'',
        regions:f.regions.map(({box,reason},j)=>({
          region_id:'img_'+num(i)+'_r'+num(j),bbox_xywh_px:box,
          bbox_xywh_norm:box.map((n,k)=>n/(k%2?f.height:f.width)),reason,
          crop_file:'crops/img_'+num(i)+'_r'+num(j)+'.png'
        }))
      }))
    };
  }
  const xmlHeader='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
  const ns='http://schemas.openxmlformats.org/';
  const ss=ns+'spreadsheetml/2006/main',rel=ns+'officeDocument/2006/relationships';
  const types='application/vnd.openxmlformats-officedocument.';
  const encode=s=>new TextEncoder().encode(s);
  function escapeXml(value){
    return String(value).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g,'')
      .replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
  }
  function zip(parts){
    if(!window.fflate)throw Error('请确认 vendor/fflate.js 与工具一同解压。');
    return fflate.zipSync(parts,{level:0});
  }
  function addXml(parts,path,body){parts[path]=[encode(xmlHeader+body),{level:5}]}
  function relationships(list){
    return '<Relationships xmlns="'+ns+'package/2006/relationships">'+list.map(([kind,target],i)=>
      `<Relationship Id="rId${i+1}" Type="${rel}/${kind}" Target="${target}"/>`).join('')+'</Relationships>';
  }
  function worksheet(rows,widths,draw){
    const columns=widths.map((w,i)=>`<col min="${i+1}" max="${i+1}" width="${w}" customWidth="1"/>`).join('');
    const letters='ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    const body=rows.map((row,i)=>{
      const cells=row.map((value,j)=>{
        const a=`r="${letters[j]}${i+1}" s="${i===0?1:2}"`;
        if(typeof value==='number')return `<c ${a}><v>${value}</v></c>`;
        return `<c ${a} t="inlineStr"><is><t xml:space="preserve">${escapeXml(value)}</t></is></c>`;
      }).join('');
      return `<row r="${i+1}" ht="${i===0?26:draw?72:44}" customHeight="1">${cells}</row>`;
    }).join('');
    return `<worksheet xmlns="${ss}" xmlns:r="${rel}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>${columns}</cols><sheetData>${body}</sheetData><autoFilter ref="A1:${letters[widths.length-1]}${rows.length}"/>${draw?'<drawing r:id="rId1"/>':''}</worksheet>`;
  }
  function anchor(p,i){
    const factor=Math.min(128/p.width,82/p.height),w=p.width*factor,h=p.height*factor;
    const emu=n=>Math.round(n*9525);
    return `<xdr:oneCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>${emu(7)}</xdr:colOff><xdr:row>${i+1}</xdr:row><xdr:rowOff>${emu((96-h)/2)}</xdr:rowOff></xdr:from><xdr:ext cx="${emu(w)}" cy="${emu(h)}"/><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="${i+1}" name="Crop ${i+1}"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId${i+1}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:oneCellAnchor>`;
  }
  function workbook(data,previews){
    const parts={},has=previews.length>0;
    const boxes=[['裁剪预览','选择理由','原图路径','选区编号','标注人','左上 X','左上 Y','宽度','高度','原图宽','原图高','裁剪文件（素材包内）','原图 SHA-256']];
    const photos=[['原图路径','标注状态','选区数','跳过原因','标注人','原图宽','原图高','原图 SHA-256']];
    for(const f of data.images){
      photos.push([f.path,status[f.status],f.regions.length,f.skip_reason,data.artist,f.width,f.height,f.sha256]);
      for(const r of f.regions)boxes.push(['',r.reason,f.path,r.region_id,data.artist,...r.bbox_xywh_px,f.width,f.height,r.crop_file,f.sha256]);
    }
    const content=[['workbook.xml','spreadsheetml.sheet.main'],['styles.xml','spreadsheetml.styles'],
      ['worksheets/sheet1.xml','spreadsheetml.worksheet'],['worksheets/sheet2.xml','spreadsheetml.worksheet']];
    if(has)content.push(['drawings/drawing1.xml','drawing']);
    addXml(parts,'[Content_Types].xml',`<Types xmlns="${ns}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="jpeg" ContentType="image/jpeg"/>${content.map(([name,type])=>`<Override PartName="/xl/${name}" ContentType="${types}${type}+xml"/>`).join('')}</Types>`);
    addXml(parts,'_rels/.rels',relationships([['officeDocument','xl/workbook.xml']]));
    addXml(parts,'xl/workbook.xml',`<workbook xmlns="${ss}" xmlns:r="${rel}"><sheets><sheet name="选区标注" sheetId="1" r:id="rId1"/><sheet name="原图清单" sheetId="2" r:id="rId2"/></sheets></workbook>`);
    addXml(parts,'xl/_rels/workbook.xml.rels',relationships([['worksheet','worksheets/sheet1.xml'],['worksheet','worksheets/sheet2.xml'],['styles','styles.xml']]));
    addXml(parts,'xl/styles.xml',`<styleSheet xmlns="${ss}"><fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font></fonts>
      <fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF205E50"/><bgColor indexed="64"/></patternFill></fill></fills>
      <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
      <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
      <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1" applyAlignment="1"><alignment vertical="center"/></xf>
      <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf></cellXfs>
      <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`);
    addXml(parts,'xl/worksheets/sheet1.xml',worksheet(boxes,[23,48,35,21,17,11,11,11,11,11,11,34,68],has));
    addXml(parts,'xl/worksheets/sheet2.xml',worksheet(photos,[40,16,12,45,17,12,12,68],false));
    if(has){
      addXml(parts,'xl/worksheets/_rels/sheet1.xml.rels',relationships([['drawing','../drawings/drawing1.xml']]));
      addXml(parts,'xl/drawings/drawing1.xml',`<xdr:wsDr xmlns:xdr="${ns}drawingml/2006/spreadsheetDrawing" xmlns:a="${ns}drawingml/2006/main" xmlns:r="${rel}">${previews.map(anchor).join('')}</xdr:wsDr>`);
      addXml(parts,'xl/drawings/_rels/drawing1.xml.rels',relationships(previews.map((_,i)=>['image','../media/'+i+'.jpeg'])));
      previews.forEach((p,i)=>{parts['xl/media/'+i+'.jpeg']=p.data});
    }
    return zip(parts);
  }
  function download(bytes,mime,filename){
    const href=URL.createObjectURL(new Blob([bytes],{type:mime})),a=document.createElement('a');
    a.href=href;a.download=filename;document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(href),60000);
  }
  async function encodeCanvas(canvas,mime){
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,mime,.9));
    if(!blob)throw Error('图片尺寸过大，请缩小选区后再试。');
    return new Uint8Array(await blob.arrayBuffer());
  }
  async function save(format,files,artist,{loadImage,release,canvasOf,busy}){
    const data=snapshot(files,artist);
    const base='取景手记_'+data.exported_at.slice(0,19).replace(/[-:]/g,'').replace('T','_');
    const raw=encode(JSON.stringify(data,null,2));
    if(format==='json')return download(raw,'application/json',base+'.json');
    const parts={'annotations.json':raw},previews=[];
    let bytes=0;
    for(const [i,f] of data.images.entries()){
      if(!f.regions.length)continue;
      busy('正在导出　'+(i+1)+' / '+files.length,i,files.length);
      const img=await loadImage(files[i].file);
      try{
        if(img.naturalWidth!==f.width||img.naturalHeight!==f.height)throw Error('原图尺寸已改变，请重新导入。');
        for(const r of f.regions){
          const small=canvasOf(img,r.bbox_xywh_px,280);
          previews.push({width:small.width,height:small.height,data:await encodeCanvas(small,'image/jpeg')});
          if(format==='zip'){
            const png=canvasOf(img,r.bbox_xywh_px);
            const content=await encodeCanvas(png,'image/png');
            png.width=png.height=1;
            bytes+=content.length;
            if(bytes>600*1024*1024)throw Error('素材包超过 600 MB，请先导出 JSON 并分批导出图片。');
            parts[r.crop_file]=content;
          }
        }
      }finally{release(img)}
    }
    const excel=workbook(data,previews);
    if(format==='xlsx')return download(excel,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',base+'.xlsx');
    parts['annotations.xlsx']=excel;
    download(zip(parts),'application/zip',base+'.zip');
  }
  return {save};
})();
