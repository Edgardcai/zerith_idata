"""Whole-root QC through the existing job, report and cancellation workflow."""
import hashlib
import json
from pathlib import Path
from html import escape

from dataqc.config import REAL_SOURCE_ROOT
from dataqc.recording_tree import recordings, relative_id, report_home


def integrate_recording_tree(app):
    from .legacy_ui import replace
    root = REAL_SOURCE_ROOT.resolve()
    # Preserve the ordinary group choices, with an explicit whole-root choice.
    old_discover = app.discover_machine_datasets
    def discover(machine):
        result = old_discover(machine)
        if str(machine or 'zerith').lower() == 'zerith' and root.is_dir():
            episodes = recordings(root)
            result['datasets'].insert(0, dict(path=str(root), name=root.name,
                relative_path='全部推理记录（递归）', parent_path=str(root.parent),
                dataset_type='hdf5', robot_type='zerith', episode_count=len(episodes)))
        return result
    app.discover_machine_datasets = discover

    old_paths = app.derive_paths
    def paths(payload):
        cfg = old_paths(payload)
        home = report_home(cfg['hdf5_root'])
        if cfg.get('robot_type') == 'zerith' and home is not None:
            key = hashlib.sha256(str(cfg['hdf5_root']).encode()).hexdigest()[:20]
            cfg['qc_root'] = home / 'runs' / key
            cfg['recursive_qc'] = True
            if payload.get('stage') == 'qc_lerobot' and not payload.get('lerobot_root'):
                cfg['lerobot_root'] = root.parent / 'lerobot'
        return cfg
    app.derive_paths = paths

    old_command = app.qc_command
    def command(cfg):
        cmd, cwd, env = old_command(cfg)
        if cfg.get('recursive_qc'):
            cmd.append('--recursive')
        return cmd, cwd, env
    app.qc_command = command

    old_h5 = app.discover_lerobot_input_h5_paths
    def h5_paths(path):
        path = Path(path).resolve()
        if report_home(path) is None or not path.is_dir():
            return old_h5(path)
        return [app.hdf5_path_for_episode_dir(p) for p in recordings(path)]
    app.discover_lerobot_input_h5_paths = h5_paths

    old_entries = app.lerobot_source_episode_entries
    def source_entries(path):
        rows = old_entries(path)
        if report_home(path) is not None and Path(path).is_dir():
            for row in rows:
                row['episode_id'] = relative_id(path, row['episode_dir'])
        return rows
    app.lerobot_source_episode_entries = source_entries

    old_episodes = app.discover_hdf5_episodes
    def episodes(path):
        rows = old_episodes(path)
        if report_home(path) is not None and Path(path).is_dir():
            for row in rows:
                row['episode_id'] = relative_id(path, row['episode_dir'])
        return rows
    app.discover_hdf5_episodes = episodes

    choice = dict(path=str(root), name=root.name, relative_path='全部推理记录（递归）',
                  parent_path=str(root.parent), dataset_type='hdf5', robot_type='zerith')
    controls = '''<section class="action-card" aria-label="全部推理记录">
      <h3>全部推理记录</h3><p style="overflow-wrap:anywhere">ROOT</p>
      <div class="actions"><button type="button" class="primary" id="qcAllRecordings">一键质检全部推理记录</button>
      <button type="button" class="primary" id="qcAllToLerobot">全部质检并转 LeRobot</button>
      <button type="button" id="viewAllRecordingReports">查看全部报告</button></div>
    </section>'''.replace('ROOT', escape(str(root)))
    sidebar_end = '      </details>\n    </section>\n    <div class="grid">'
    app.HTML = replace(app.HTML, sidebar_end,
                       '      </details>\n' + controls + '\n    </section>\n    <div class="grid">')
    script = '''
    const allRecordingChoice = CHOICE;
    function selectAllRecordings() {
      document.getElementById('hostMachine').value='zerith';
      currentMachine='zerith';
      const select=document.getElementById('sourceDatasetSelect');
      if(!Array.from(select.options).some(o=>o.value===allRecordingChoice.path)) {
        select.add(new Option('全部推理记录（递归）', allRecordingChoice.path),0);
      }
      select.value=allRecordingChoice.path;
      applyDirectHdf5Dataset(allRecordingChoice);
      document.getElementById('customDatasetPath').value=allRecordingChoice.path;
    }
    document.getElementById('qcAllRecordings').onclick=async()=>{
      selectAllRecordings(); await runStage('qc');
    };
    document.getElementById('qcAllToLerobot').onclick=async()=>{
      selectAllRecordings();
      document.getElementById('lerobotRoot').value=LEROBOT_OUTPUT;
      savePathHistory('lerobotRoot');
      await runStage('qc_lerobot');
    };
    document.getElementById('viewAllRecordingReports').onclick=async()=>{
      selectAllRecordings(); await refreshStatus(); setPanel('qc');
    };
'''.replace('LEROBOT_OUTPUT', json.dumps(str(root.parent / 'lerobot'))).replace('CHOICE', json.dumps(choice, ensure_ascii=False).replace('<', '\\u003c'))
    app.HTML = replace(app.HTML, '    async function runStage(stage) {', script + '\n    async function runStage(stage) {')
    # A root choice must not capture the selection of one of its child groups.
    app.HTML = replace(app.HTML, 'const found = discoveredSourceDatasets.find(item => {',
        'const found = [...discoveredSourceDatasets].sort((a,b)=>String(b.path||" ").length-String(a.path||" ").length).find(item => {')
