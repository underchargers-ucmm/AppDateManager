import {useId, useRef, useState, type ReactNode} from 'react';
import {NavIcon, type IconName} from './nav-icon';

export const guides = {
  Dashboard: ['See what’s running and what finished.', 'Open Build Queue to manage jobs, or open Logs on a recent run to see its output.'],
  Tasks: ['Give your Claude chats long tasks without approvals.', 'Write what should be done, choose the time and press Start. Then type continue in any Claude chat and name the project. ADM saves the progress, stops each task by itself when its time is over, and keeps the others on. In use now shows which chat or task uses which device, browser profile or folder, with a stop button for each.'],
  'Task setup': ['Everything a task needs, checked once.', 'Use the buttons for what needs you, then run the rehearsal until macOS asks nothing. READY is saved for all later tasks.'],
  Projects: ['Enroll sources and run local project pipelines.', 'Choose a project to check its environment or access. Use its card to fetch, validate, build, or edit the configuration.'],
  'Development Files': ['Edit approved files in a separate checkout.', 'Prepare the checkout, open an approved path, then use Regression Guard to check protected features before accepting a change.'],
  Browser: ['Browse any site in the profile you chose.', 'Type an address to start. Use Sign in or open in Chrome for passwords, CAPTCHAs, extensions and developer tools: ADM and agents disconnect while you do it. Agents can browse only the sites you name, for four hours, and you can take control back at any time.'],
  'Your Chrome': ['Open your own Chrome in the right profile.', 'These are the profiles you already have in Google Chrome, with their sign-ins and extensions. Choose one for each project, then open it from here. ADM reads only the names of the profiles.'],
  'Browser profiles': ['Keep sign-ins, cookies, extensions and downloads apart.', 'Add as many profiles as you like, for example one for each GitHub or Supabase account. Link a profile to a project and choose who can use it. The active accounts always show here.'],
  'AI Workspace': ['Review Claude’s QA questions and connect the project’s ChatGPT conversation.', 'Enable the reviewer and browser separately, grant the intended MCP operations, and review deferred owner decisions here.'],
  Terminal: ['Run commands in a project shell or use saved recipes.', 'Prepare the project checkout first. Interactive shells need Full Development Access. Recipes run the commands approved in project settings.'],
  'Build Queue': ['Manage queued and running work.', 'Pause the queue to hold new work while the active job finishes. Open Logs to follow a run or cancel a job before publication.'],
  'Live Logs': ['Read and search output saved for a job.', 'Select a job, then filter its output or open Build stages to see which step failed. Use Follow output to jump to incoming lines.'],
  'Build History': ['Review completed jobs and their outcomes.', 'Filter by result, then open Logs to inspect failed or successful runs. Retry is available for eligible jobs.'],
  Artifacts: ['Inspect and export files produced by ADM.', 'Check the checksum or package identity before using an artifact. Use APK recovery to verify retained output from a failed build.'],
  'OTA Updates': ['Check and release compatible Expo updates.', 'Capture an installed APK baseline, compare it with the target commit, then review the exact channel and rollout before publishing.'],
  'GitHub accounts': ['Use a different GitHub account for each project.', 'Add an account, enter the code on GitHub, then choose its projects. Fetches, builds, pushes and gh commands of a project use its account, also when Claude runs them. With another account behind the login ADM stops.'],
  'Supabase accounts': ['Use a different Supabase account for each project.', 'Make an access token in the account you want to add, paste it here once, then choose its projects. Supabase commands of a project use its account, also when Claude runs them. Build scripts do not get it. A token opens every project of that account.'],
  'Key Manager': ['Manage credentials in macOS Keychain.', 'Add or import a credential, assign it to a project and environment, then use Validate to check access.'],
  'Device Lab': ['Set up test devices and run Android scenarios.', 'Verify Android signing, then choose Emulators or Physical devices. App actions require a verified APK.'],
  Environment: ['Check tools and project inputs before a run.', 'Start with Diagnostics. Use the other sections to verify project variables, choose Node, manage the Android SDK, or run browser tests.'],
  Settings: ['Manage the local worker, ADM updates, and integrations.', 'Choose the relevant section to change startup behavior, review MCP access, sync optional metadata, or import a project template.'],
  'Project configuration': ['Choose a source, build adapter, and target platforms.', 'Use Pipeline to enter commands and output paths. Android and Expo settings appear for compatible adapters.'],
  'Project pipeline': ['Set the commands ADM uses to validate and build the project.', 'Put one argument on each line, starting with the executable. Use repository-relative paths for build outputs.'],
  'Android configuration': ['Pin the Android package and release signing identity.', 'Enter both certificate fingerprints and the existing keystore alias. Save signing passwords in Key Manager.'],
  'Expo configuration': ['Set the approved Expo project, update channel, and rollout.', 'Use the same environment and build profile as the installed release. Check compatibility in OTA Updates before publishing.'],
  'Regression Guard': ['Protect working features and their dependencies.', 'Register the paths and required checks. Validate the exact fetched head before pinning it as the reviewed baseline.'],
  'Full terminal': ['Let Claude run any command in any folder without asking for each one.', 'Turn it on, choose the project’s folders, then open a tab or run a command. Only Claude and you can use it. Deleting outside the project’s folders still needs your approval.'],
  'Interactive terminal': ['Open a shell inside the project checkout.', 'Choose a working directory and create a session. Protected shells can use credentials explicitly assigned for local terminal access.'],
  'Terminal recipes': ['Run a named command approved for this project.', 'Configure recipes in Project settings. Select one here to run it and inspect its output or respond to a prompt.'],
  'APK recovery': ['Verify retained Android build output without rebuilding.', 'Select a failed build, then open its recovery job to review checksum, signing, and package verification.'],
  'Release approvals': ['Review requests that need a local release decision.', 'Check the exact project, source, and target before approving. Open the queued job to follow its result.'],
  'OTA compatibility': ['Compare a commit with the verified installed APK.', 'Use a fetched commit and an installed baseline. The result tells you whether it matches or needs another native build.'],
  'Installed baseline': ['Record the APK currently installed on a test device.', 'Enter the connected device’s ADB serial, capture the baseline, then classify the target commit.'],
  'Release history': ['Review releases and their provider receipts.', 'Reconcile uncertain results, advance a published rollout, or choose a verified group for rollback.'],
  'Owner host access': ['Let authorized AI connections work on this Mac.', 'Enable once. Per-project grants still apply; disable here at any time.'],
  'Project access': ['Choose what MCP can do for this project.', 'Review the listed operations before saving an access profile. Release actions still have their own approval step.'],
  'Project inputs': ['Check required values and environment assignments.', 'Choose an environment and validate it here. Use Key Manager to update credential values or assignments.'],
  'Managed Node': ['Select the Node version this project uses.', 'Choose an available version, then review the confirmation before ADM installs or selects it.'],
  'Android SDK': ['Manage Android build and emulator packages.', 'Refresh the package list, then select the versions needed for the project’s build or test devices.'],
  'Web Lab': ['Run the actual TSKR Expo Web app at a pinned commit.', 'Authorize an isolated backend, run Client and Tasker scenarios, and inspect verified screenshots and differences.'],
  'Browser Lab': ['Run browser tests in dedicated Chromium.', 'Choose an approved origin and a test scenario. Review the reported steps and captured evidence after the run.'],
  Diagnostics: ['Check the selected local toolchain.', 'Run diagnostics to see which executables, SDK packages, and devices ADM can find.'],
  'App updates': ['Check for a signed update to AppDateManager.', 'Wait for jobs to finish, then review and install the available version. Check the migration and worker status after restart.'],
  'MCP permissions': ['Review what MCP connections can access.', 'Select the connection profile and grant only the intended projects and operations. Use the connection status to verify the active grants.'],
  'Permission rules': ['Decide which agent actions run by themselves and which ask you first.', 'Deny always wins. Otherwise the most specific rule applies. Ask me covers operations you already granted under MCP access. Releases keep their own approval.'],
  'Agent terminal': ['Set what agents can run without asking you.', 'macOS enforces the folders, commands and network you choose here. Anything outside them needs the host terminal, which asks you for one call or one hour.'],
  'Approve from your phone': ['Decide agent requests on your own approval page.', 'Sign in to ADM Cloud with a second factor. ADM accepts a decision only from a session that passed it, so the Mac cannot approve for you.'],
  'Approve in Telegram': ['Decide agent requests from a private Telegram chat. Optional.', 'Create a bot, connect it here, then send the pairing code from your phone. ADM accepts decisions only from that account and only on the message it sent.'],
  'Mac resources': ['See disk, memory and queued work before a build starts.', 'ADM runs one large build at a time. A queued build waits for its turn and for the project’s minimum free storage, then starts by itself. Change the minimum in the project’s settings.'],
  'ADM Cloud': ['Sync optional ADM metadata with an approved account.', 'Sign in, then choose the projects you want to sync. Review conflicts before applying remote changes.'],
  'Provider usage': ['Review Supabase plan details and locally recorded quotas.', 'Refresh the plan when provider access is configured. Enter dashboard usage with the matching units and billing period.'],
  'Background worker': ['Control when the local worker runs.', 'Pause the queue, change login startup, or restart the worker after checking for active jobs.'],
  'Project templates': ['Import starter project configurations.', 'Open an imported project and check its repository, commands, and release identity before enabling automation.'],
  'Android verification': ['Check Android build and signing prerequisites.', 'Refresh the tool and artifact checks, or run the local keystore check to compare the configured signing identity.'],
  'Emulator pair': ['Assign two Android test devices to the project.', 'Pick dedicated devices, save the Client and Tasker assignments, then confirm each test identity.'],
  'Connected devices': ['See the devices currently visible to ADB.', 'Refresh Android verification after connecting a device or authorizing USB debugging.'],
  'Physical devices': ['Pair or assign dedicated Android phones.', 'Use Wireless debugging or connect via USB, authorize the phone, then select a verified APK for app tests.'],
  'Shared tasks': ['Claude and ChatGPT share the work in this project here.', 'Name a lead if one AI should hand out the tasks. ADM stops an AI from changing files that another one has taken. In terminals and Git, ADM cannot see which files a command changes.'],
  'Live screens': ['See and use iPhone simulators, Android emulators and phones here.', 'Assign a device, then show its screen. Click to tap, drag to swipe, scroll, and type after tapping a field. Agents can use the devices only while you let them, and never see password fields or other apps. Nothing is reset, and accounts stay signed in.'],
  'Test accounts': ['Manage dedicated sign-in accounts for the assigned devices.', 'Store only test accounts in Keychain and confirm the identities on their assigned devices.'],
  'Device automation': ['Run actions on the authorized test pair.', 'Select the exact APK for app actions. Use quick controls for one task or run a paired scenario and review its receipts.'],
  'Screen previews': ['View the screens of dedicated test emulators.', 'Choose a local mirror, paired video, or a bounded remote preview. Use test accounts and keep sensitive data off screen.'],
  'Paired scenario': ['Run a sequence of steps on the Client and Tasker devices.', 'Start from a preset or edit the plan, then inspect each step and its evidence under Previous runs.'],
  'Credential editor': ['Add or change a credential and its project assignments.', 'Review the destination project, environment, and variable name before saving. Credential values stay in Keychain.'],
} as const;

export type Guide = keyof typeof guides;

export function ModuleInfo({topic, label = topic, icon = 'Info'}: {topic: Guide; label?: string; icon?: IconName}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const dismiss = useRef<HTMLButtonElement>(null);
  const title = useId();
  const description = useId();
  const [open, setOpen] = useState(false);
  const [summary, action] = guides[topic];
  const restoreFocus = () => {
    setOpen(false);
    toggle.current?.focus();
  };
  const close = () => {
    const element = dialog.current;
    if (!element) return;
    if (element.dataset.fallback) {
      element.removeAttribute('open');
      restoreFocus();
    } else {
      element.close();
    }
  };
  const show = () => {
    const element = dialog.current;
    if (!element) return;
    if (typeof element.showModal === 'function') {
      element.showModal();
    } else {
      element.dataset.fallback = 'true';
      element.setAttribute('open', '');
      dismiss.current?.focus();
    }
    setOpen(true);
  };

  return <>
    <button type="button" className="module-info" ref={toggle} aria-label={'About ' + label} aria-haspopup="dialog"
      aria-expanded={open} title={'About ' + label} onClick={show}>
      <NavIcon label="Info" size={18}/>
    </button>
    <dialog ref={dialog} className="module-guide" aria-modal="true" aria-labelledby={title} aria-describedby={description}
      onClick={event => {if (event.target === event.currentTarget) close();}} onClose={restoreFocus} onKeyDown={event => {
        if (!event.currentTarget.dataset.fallback) return;
        if (event.key === 'Escape') close();
        if (event.key === 'Tab') event.preventDefault();
      }}>
      <div className="module-guide-card">
        <div className="module-guide-top">
          <span className="icon-tile"><NavIcon label={icon} size={23}/></span>
          <button type="button" className="module-info" ref={dismiss} aria-label="Close help"
            onClick={close}><NavIcon label="Close"/></button>
        </div>
        <h2 id={title}>{label}</h2>
        <p className="guide-summary" id={description}>{summary}</p>
        <p>{action}</p>
      </div>
    </dialog>
  </>;
}

export function ModuleTitle({topic, children, icon, level = 2}: {
  topic: Guide; children?: string; icon?: IconName; level?: 2 | 3 | 4;
}) {
  const Heading = level === 2 ? 'h2' : level === 3 ? 'h3' : 'h4';
  const label = children ?? topic;
  return <div className="module-title"><Heading>{label}</Heading><ModuleInfo topic={topic} label={label} icon={icon}/></div>;
}

type ModuleSection = {label: string; icon?: IconName; content: ReactNode};
export function ModuleSections({label, sections, initial}: {label: string; sections: ModuleSection[]; initial?: string}) {
  const id = useId();
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const [visited, setVisited] = useState<string[]>(initial ? [initial] : []);
  const active = visited.find(value => sections.some(section => section.label === value)) ?? sections[0]?.label;
  const select = (value: string) => setVisited(previous => [...new Set([value, ...previous, ...(active ? [active] : [])])]);

  return <>
    <div className="module-tabs" role="tablist" aria-label={label}>
      {sections.map((section, index) => <button key={section.label} type="button" ref={element => {tabs.current[index] = element;}}
        id={id + '-tab-' + index} role="tab" aria-controls={id + '-section-' + index} aria-selected={active === section.label}
        tabIndex={active === section.label ? 0 : -1} onClick={() => select(section.label)} onKeyDown={event => {
          const next = {ArrowLeft: (index + sections.length - 1) % sections.length,
            ArrowRight: (index + 1) % sections.length, Home: 0, End: sections.length - 1}[event.key];
          if (next === undefined) return;
          event.preventDefault();
          select(sections[next].label);
          tabs.current[next]?.focus();
        }}>{section.icon && <NavIcon label={section.icon} size={16}/>} {section.label}</button>)}
    </div>
    {sections.map((section, index) => <div key={section.label} role="tabpanel" id={id + '-section-' + index}
      aria-labelledby={id + '-tab-' + index} hidden={section.label !== active}>
      {(section.label === active || visited.includes(section.label)) && section.content}
    </div>)}
  </>;
}
