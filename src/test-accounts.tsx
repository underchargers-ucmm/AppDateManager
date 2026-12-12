import {confirmAction} from './action-feedback';
import {ModuleTitle} from './module-guide';
import {useEffect,useState} from 'react';
import {adm} from './adm';

type Role='client'|'tasker';
type Account={id:string;label:string;email:string;updated:number};
type Vault={accounts:Account[];assignments:Partial<Record<Role,string>>};
const roles:Role[]=['client','tasker'];

export function TestAccounts({project,paired,refreshDevices}:{project:string;paired:boolean;refreshDevices:()=>Promise<void>}) {
  const [vault,setVault]=useState<Vault>();
  const [editing,setEditing]=useState<string|null>(null);
  const [label,setLabel]=useState('');
  const [email,setEmail]=useState('');
  const [password,setPassword]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  useEffect(()=>{
    let live=true;
    adm<Vault>('test_accounts',{project,operation:'list'}).then(v=>{if(live)setVault(v);}).catch(e=>{if(live)setError(String(e));});
    return()=>{live=false;};
  },[project,paired]);
  const perform=async(operation:string,fields:Record<string,unknown>={},refresh=true)=>{
    setBusy(true);setError('');setNotice('');
    try {
      const result=await adm<Vault|boolean>('test_accounts',{project,operation,...fields});
      if(typeof result!=='boolean')setVault(result);
      if(refresh)await refreshDevices();
      return true;
    } catch(e){setError(String(e));return false;} finally{setBusy(false);}
  };
  const clear=()=>{setEditing(null);setLabel('');setEmail('');setPassword('');};
  const save=async()=>{
    const value=password||undefined;
    setPassword('');
    if(await perform('save',{account:editing,label,email,password:value})){clear();setNotice('Test account saved locally.');}
  };
  const copy=async(account:Account,field:'email'|'password')=>{
    if(field==='password'&&!await confirmAction('Copy this saved password to the Mac clipboard? Other local apps may read the clipboard. Paste only into the official Google sign-in window, then replace the clipboard contents.'))return;
    if(await perform('copy',{account:account.id,field,approved:true},false))setNotice(field==='password'?'Password copied locally. Paste into Google sign-in, then replace the clipboard.':'Email copied locally.');
  };
  return <section className="panel">
    <div className="section-heading"><div><ModuleTitle topic="Test accounts" icon="Users">Test accounts</ModuleTitle><small>Local dedicated Google accounts · macOS Keychain</small></div></div>
    <p>Save existing test accounts, assign each to one device, then sign in through Google's actual sign-in screen. Passwords are never returned to the UI or made available to MCP. Google account creation, MFA and CAPTCHA remain manual.</p>
    {busy&&<p role="status">Updating test accounts…</p>}{error&&<p className="error" role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    <div className="fields">
      {roles.map(role=><label key={role}>{role==='client'?'Client · Device 01':'Tasker · Device 02'}
        <select disabled={busy||!paired||!vault} value={vault?.assignments[role]??''} onChange={e=>void perform('assign',{role,account:e.target.value||null})}>
          <option value="">Unassigned</option>{vault?.accounts.map(a=><option key={a.id} value={a.id}>{a.label} · {a.email}</option>)}
        </select></label>)}
    </div>
    {vault?.accounts.map(a=><div key={a.id} className="project-row"><div className="project-identity"><b>{a.label}</b><small>{a.email}</small><small>{roles.filter(r=>vault.assignments[r]===a.id).join(', ')||'Unassigned'} · Password in Keychain</small></div>
      <div className="actions"><button disabled={busy} onClick={()=>void copy(a,'email')}>Copy email</button>
        <button disabled={busy} onClick={()=>void copy(a,'password')}>Copy password</button>
        <button disabled={busy} onClick={()=>{setEditing(a.id);setLabel(a.label);setEmail(a.email);setPassword('');}}>Edit</button>
        <button disabled={busy} onClick={async()=>{if(await confirmAction('Remove this local account and its saved password? This does not delete the Google account or sign out the emulator.'))void perform('delete',{account:a.id}).then(ok=>{if(ok){if(editing===a.id)clear();setNotice('Test account removed locally.');}});}}>Remove</button></div></div>)}
    <form onSubmit={e=>{e.preventDefault();void save();}}>
      <div className="fields">
        <label>Test account label<input required maxLength={80} value={label} onChange={e=>setLabel(e.target.value)} placeholder="Client test 01"/></label>
        <label>Google email<input required type="email" maxLength={254} value={email} onChange={e=>setEmail(e.target.value)} autoComplete="off"/></label>
        <label className="wide">Password<input type="password" required={!editing} maxLength={1024} value={password} onChange={e=>setPassword(e.target.value)} autoComplete="new-password" placeholder={editing?'Leave blank to retain saved password':'Enter existing test account password'}/></label>
      </div>
      <div className="actions"><button className="primary" type="submit" disabled={busy||!vault}>{editing?'Update account':'Add test account'}</button>
      {editing&&<button type="button" onClick={clear}>Cancel edit</button>}</div>
    </form>
    <small>Changing an assigned identity clears manual login confirmation. Removing a saved account does not revoke its Google session. Never use personal or production-user credentials.</small>
  </section>;
}
