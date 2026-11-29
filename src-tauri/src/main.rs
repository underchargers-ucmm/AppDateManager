use serde::{Deserialize, Serialize};
use std::{path::{Path,PathBuf},process::Command,fs,sync::Mutex};
use tauri::{Manager,State};
#[derive(Clone,Serialize,Deserialize)]
struct Project { name:String, path:String, branch:String, test:Vec<String>, build:Vec<String>, auto:bool, last:Option<String> }
#[derive(Serialize)]
struct Receipt { sha:String, status:String, log:String }
#[derive(Default)]
struct Gate(Mutex<()>);
fn store(app:&tauri::AppHandle)->Result<PathBuf,String>{
 let p=app.path().app_data_dir().map_err(|e|e.to_string())?; fs::create_dir_all(&p).map_err(|e|e.to_string())?; Ok(p.join("projects.json"))
}
#[tauri::command]
fn load(app:tauri::AppHandle)->Result<Vec<Project>,String>{
 let p=store(&app)?; if !p.exists(){return Ok(vec![])} serde_json::from_slice(&fs::read(p).map_err(|e|e.to_string())?).map_err(|e|e.to_string())
}
#[tauri::command]
fn save(app:tauri::AppHandle,projects:Vec<Project>)->Result<(),String>{
 let p=store(&app)?; let tmp=p.with_extension("tmp"); fs::write(&tmp,serde_json::to_vec_pretty(&projects).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?; fs::rename(tmp,p).map_err(|e|e.to_string())
}
fn run(dir:&Path,args:&[String],log:&mut String)->Result<String,String>{
 let (program,rest)=args.split_first().ok_or("Empty command")?;
 let out=Command::new(program).args(rest).current_dir(dir).output().map_err(|e|e.to_string())?;
 let stdout=String::from_utf8_lossy(&out.stdout).into_owned();
 log.push_str(&format!("\n[{}] exit {}\n{}\n{}",program,out.status,stdout,String::from_utf8_lossy(&out.stderr)));
 if !out.status.success(){return Err(format!("{} failed",program))} Ok(stdout.trim().to_owned())
}
fn git(dir:&Path,args:&[&str],log:&mut String)->Result<String,String>{let a=std::iter::once("git".to_owned()).chain(args.iter().map(|s|s.to_string())).collect::<Vec<_>>();run(dir,&a,log)}
fn execute(p:Project,force:bool)->Receipt{
 let mut log=String::new(); let mut sha=String::new();
 let result=(||->Result<String,String>{
 let dir=Path::new(&p.path); if !dir.is_absolute()||!dir.is_dir(){return Err("Use an absolute existing checkout path".into())}
 if p.branch.is_empty()||p.branch.starts_with('-'){return Err("Invalid branch".into())}
 git(dir,&["check-ref-format","--branch",&p.branch],&mut log)?;
 if !git(dir,&["status","--porcelain"],&mut log)?.is_empty(){return Err("Checkout is dirty".into())}
 let refspec=format!("refs/heads/{}",p.branch);
 git(dir,&["fetch","--no-tags","origin",&refspec],&mut log)?;
 sha=git(dir,&["rev-parse","FETCH_HEAD"],&mut log)?;
 if !force && p.last.as_deref()==Some(sha.as_str()){return Ok("unchanged".into())}
 git(dir,&["checkout","--detach",&sha],&mut log)?;
 if p.test.is_empty()||p.build.is_empty(){return Err("Validation and build commands are required".into())}
 run(dir,&p.test,&mut log)?;
 run(dir,&p.build,&mut log)?;
 Ok("success".into())
 })();
 let status=match result{Ok(s)=>s,Err(e)=>{log.push_str(&format!("\nERROR: {e}")); "failed".into()}};
 Receipt{sha,status,log}
}
#[tauri::command]
async fn build(app:tauri::AppHandle,project:Project,force:bool)->Result<Receipt,String>{
 tauri::async_runtime::spawn_blocking(move||{
 let gate=app.state::<Gate>(); let _lock=gate.0.try_lock().map_err(|_|"Another build is running")?;
 let receipt=execute(project,force); let dir=app.path().app_data_dir().map_err(|e|e.to_string())?.join("logs");
 fs::create_dir_all(&dir).map_err(|e|e.to_string())?;
 let stamp=std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e|e.to_string())?.as_nanos();
 fs::write(dir.join(format!("{stamp}.log")),&receipt.log).map_err(|e|e.to_string())?;
 Ok(receipt)
 }).await.map_err(|e|e.to_string())?
}
fn main(){tauri::Builder::default().manage(Gate::default()).invoke_handler(tauri::generate_handler![load,save,build]).run(tauri::generate_context!()).expect("ADM failed");}
