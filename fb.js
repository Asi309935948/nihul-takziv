// שכבת Firebase: התחברות ומסד נתונים משותף
import {initializeApp} from 'https://www.gstatic.com/firebasejs/10.12.2/firebase-app.js';
import {initializeFirestore,persistentLocalCache,doc,collection,setDoc,updateDoc,deleteDoc,addDoc,getDoc,onSnapshot} from 'https://www.gstatic.com/firebasejs/10.12.2/firebase-firestore.js';
import {getAuth,onAuthStateChanged,signInWithEmailAndPassword,createUserWithEmailAndPassword,signOut,updateProfile,sendPasswordResetEmail} from 'https://www.gstatic.com/firebasejs/10.12.2/firebase-auth.js';

const app=initializeApp(window.FB_CONFIG);
let fs;try{fs=initializeFirestore(app,{localCache:persistentLocalCache()})}catch(e){fs=initializeFirestore(app,{})}
const auth=getAuth(app);

const ERR={'permission-denied':'invalid_argument','not-found':'invalid_argument','invalid-argument':'invalid_argument','resource-exhausted':'quota_exceeded','unavailable':'unavailable'};
const mapErr=e=>({code:ERR[e&&e.code]||'unavailable',message:String(e&&e.message||e)});
const wrap=p=>p.catch(e=>{throw mapErr(e)});
const isObj=v=>v&&typeof v==='object'&&!Array.isArray(v);
const flat=(o,pre='',out={})=>{for(const k in o){const key=pre?pre+'.'+k:k;if(isObj(o[k])&&Object.keys(o[k]).length)flat(o[k],key,out);else out[key]=o[k]}return out};
const meta=m=>({fromCache:m.fromCache,hasPendingWrites:m.hasPendingWrites});
const snapD=s=>({id:s.id,exists:s.exists(),data:()=>s.data(),metadata:meta(s.metadata)});

function mkDoc(path){
  const r=doc(fs,path);
  return{id:r.id,path,
    set:d=>wrap(setDoc(r,d)),update:d=>wrap(updateDoc(r,flat(d))),delete:()=>wrap(deleteDoc(r)),
    get:async()=>snapD(await getDoc(r)),
    onSnapshot:(next,err)=>onSnapshot(r,{includeMetadataChanges:true},s=>next(snapD(s)),e=>err&&err(mapErr(e)))};
}
function mkCol(path){
  const c=collection(fs,path);
  return{path,
    doc:id=>mkDoc(path+'/'+(id||doc(c).id)),
    add:async d=>{const r=await wrap(addDoc(c,d));return mkDoc(path+'/'+r.id)},
    onSnapshot:(next,err)=>onSnapshot(c,{includeMetadataChanges:true},s=>next({docs:s.docs.map(snapD),size:s.size,empty:s.empty,metadata:meta(s.metadata)}),e=>err&&err(mapErr(e)))};
}
const db={doc:mkDoc,collection:mkCol};

// שמות המשתמשים נשמרים במסמך אחד
let names={};
const user={
  id:async()=>auth.currentUser?auth.currentUser.uid:null,
  can:async()=>true,
  profiles:async ids=>{try{const s=await getDoc(doc(fs,'meta/users'));names=s.exists()?s.data():{}}catch(e){}const o={};for(const id of ids)o[id]={name:names[id]||''};return o}
};

/* ---------- מסך כניסה ---------- */
const HE={'auth/invalid-credential':'המייל או הסיסמה לא נכונים.','auth/wrong-password':'הסיסמה לא נכונה.','auth/user-not-found':'אין משתמש עם המייל הזה.','auth/invalid-email':'כתובת המייל לא תקינה.','auth/email-already-in-use':'כבר יש משתמש עם המייל הזה. לחצו "כניסה".','auth/weak-password':'הסיסמה צריכה להיות לפחות 6 תווים.','auth/admin-restricted-operation':'ההרשמה לאפליקציה סגורה.','auth/operation-not-allowed':'ההרשמה לאפליקציה סגורה.','auth/too-many-requests':'יותר מדי ניסיונות. נסו שוב בעוד כמה דקות.','auth/network-request-failed':'אין חיבור לאינטרנט.'};
const msg=e=>HE[e&&e.code]||'משהו לא הצליח. נסו שוב.';
function loginUI(){
  if(document.getElementById('login'))return;
  document.body.insertAdjacentHTML('beforeend',`<div id="login" class="tFull"><form class="tCard" id="lgForm" style="text-align:start">
   <h2 style="text-align:center">התקציב של הבית</h2>
   <div class="seg"><button type="button" data-lg="in" aria-pressed="true">כניסה</button><button type="button" data-lg="up" aria-pressed="false">הרשמה ראשונה</button></div>
   <label id="lgNameL" hidden>השם שלך<input id="lgName" autocomplete="name" maxlength="30"></label>
   <label>מייל<input id="lgMail" type="email" autocomplete="email" inputmode="email" required></label>
   <label>סיסמה<input id="lgPass" type="password" autocomplete="current-password" minlength="6" required></label>
   <p id="lgErr" class="neg" style="margin:0"></p>
   <button class="b" type="submit" id="lgGo">כניסה</button>
   <button class="b g" type="button" id="lgReset">שכחתי סיסמה</button></form></div>`);
  let mode='in';const $=s=>document.querySelector(s);
  document.querySelectorAll('[data-lg]').forEach(b=>b.addEventListener('click',()=>{mode=b.dataset.lg;document.querySelectorAll('[data-lg]').forEach(x=>x.setAttribute('aria-pressed',x===b));$('#lgNameL').hidden=mode!=='up';$('#lgGo').textContent=mode==='up'?'הרשמה':'כניסה';$('#lgPass').autocomplete=mode==='up'?'new-password':'current-password';$('#lgErr').textContent=''}));
  $('#lgReset').addEventListener('click',async()=>{const m=$('#lgMail').value.trim();if(!m){$('#lgErr').textContent='כתבו קודם את המייל.';return}try{await sendPasswordResetEmail(auth,m);$('#lgErr').textContent='נשלח מייל לאיפוס הסיסמה.'}catch(e){$('#lgErr').textContent=msg(e)}});
  $('#lgForm').addEventListener('submit',async e=>{e.preventDefault();const m=$('#lgMail').value.trim(),p=$('#lgPass').value;$('#lgGo').disabled=true;$('#lgErr').textContent='';
    try{if(mode==='up'){const c=await createUserWithEmailAndPassword(auth,m,p);const n=$('#lgName').value.trim();if(n){await updateProfile(c.user,{displayName:n});try{await setDoc(doc(fs,'meta/users'),{[c.user.uid]:n},{merge:true})}catch(x){}}}else await signInWithEmailAndPassword(auth,m,p)}
    catch(er){$('#lgErr').textContent=msg(er)}$('#lgGo').disabled=false});
}
function outBtn(){
  if(document.getElementById('outBtn'))return;
  const row=document.querySelector('.top .row');if(!row)return;
  row.insertAdjacentHTML('beforeend','<button id="outBtn" style="background:rgba(255,255,255,.15);color:#fff;border:0;border-radius:10px;min-height:36px;padding:0 12px;font:600 14px Heebo,sans-serif;cursor:pointer">יציאה</button>');
  document.getElementById('outBtn').addEventListener('click',()=>signOut(auth));
}

let resolveReady;const readyP=new Promise(r=>resolveReady=r);let started=false;
onAuthStateChanged(auth,async u=>{
  if(!u){if(started){location.reload();return}loginUI();return}
  const l=document.getElementById('login');if(l)l.remove();outBtn();
  try{await setDoc(doc(fs,'meta/users'),{[u.uid]:u.displayName||(u.email||'').split('@')[0]},{merge:true})}catch(e){}
  if(!started){started=true;resolveReady(u)}
});
window.FBR({db,user,ready:()=>readyP});
