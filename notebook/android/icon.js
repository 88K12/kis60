// 앱 아이콘 그리기: node icon.js <res 폴더>
const {chromium}=require('playwright'),fs=require('fs'),res=process.argv[2];
const book=`<g transform="translate(54 54) scale(.56) translate(-54 -54)"><path d="M18 8h66a10 10 0 0 1 10 10v76a10 10 0 0 1-10 10H18z" fill="#8f2b1b"/><path d="M18 8h66a10 10 0 0 1 10 10v71H18z" fill="#fff"/><path d="M18 4h66a10 10 0 0 1 10 10v70a8 8 0 0 1-8 8H18z" fill="#b93a26"/><path d="M14 8a4 4 0 0 1 4-4h12v88H14z" fill="#862817"/><path d="M26 12v72" stroke="#fff" stroke-width="2.5" stroke-dasharray="5 4"/><rect x="38" y="18" width="46" height="22" rx="3" fill="#fff"/><path d="M45 26h32M45 33h20" stroke="#1d1a14" stroke-width="3.5" stroke-linecap="round"/><path d="M42 60h38c0 11-7 17-14 17H56c-7 0-14-6-14-17ZM53 54c-3-4 3-5 0-9M61 54c-3-4 3-5 0-9M69 54c-3-4 3-5 0-9" fill="none" stroke="#fff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/></g>`;
(async()=>{const b=await chromium.launch(),p=await b.newPage();
for(const[d,k]of[['mdpi',1],['hdpi',1.5],['xhdpi',2],['xxhdpi',3],['xxxhdpi',4]]){fs.mkdirSync(`${res}/mipmap-${d}`,{recursive:true});
 for(const[n,z,box,bg]of[['icon_front',108,'0 0 108 108',''],['icon',48,'18 18 72 72','<rect x="18" y="18" width="72" height="72" rx="15" fill="#ffd04d"/>']]){const q=z*k;await p.setViewportSize({width:q,height:q});
 await p.setContent(`<body style="margin:0"><svg style="display:block" width="${q}" height="${q}" viewBox="${box}">${bg}${book}</svg>`);await p.screenshot({path:`${res}/mipmap-${d}/${n}.png`,omitBackground:true})}}
await b.close()})();
