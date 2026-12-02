import shutil
import subprocess
from pathlib import Path

from dataqc import config
from dataqc.io import read_json, write_json
from dataqc.recording_tree import recordings, relative_id
from test_pipeline import source


def test_recursive_recordings_ignore_reports_partial_and_symlinks(tmp_path):
    for name in ('group1/same', 'group2/deeper/same', '.qc_reports/fake', 'group3/writing.partial'):
        p=tmp_path/name;p.mkdir(parents=True);(p/'episode.hdf5').touch()
    (tmp_path/'alias').symlink_to(tmp_path/'group1',target_is_directory=True)
    assert [relative_id(tmp_path,p) for p in recordings(tmp_path)]==['group1/same','group2/deeper/same']


def test_root_button_uses_recursive_pipeline_and_local_reports(tmp_path,monkeypatch):
    root=tmp_path/'inference_recordings';(root/'group'/'episode1').mkdir(parents=True)
    (root/'group'/'episode1'/'episode.hdf5').touch()
    monkeypatch.setattr(config,'REAL_SOURCE_ROOT',root)
    from integrations import recording_tree
    monkeypatch.setattr(recording_tree,'REAL_SOURCE_ROOT',root)
    import workbench
    app=workbench.load_legacy()
    cfg=app.derive_paths(dict(hdf5_root=str(root),robot_type='zerith'))
    assert cfg['qc_root'].is_relative_to(root/'.qc_reports'/'runs')
    cmd,_,_=app.qc_command(cfg)
    assert '--recursive' in cmd and cmd[cmd.index('--input')+1]==str(root)
    assert 'id="qcAllRecordings"' in app.HTML and 'id="viewAllRecordingReports"' in app.HTML
    card = app.HTML.split('<section class="action-card" aria-label="全部推理记录">', 1)[1]
    controls, following = card.split('</section>', 1)
    assert following.lstrip().startswith('</section>\n    <div class="grid">')
    assert controls.count('<p') == 1 and str(root) in controls
    assert controls.count('<button') == 3
    from integrations.market_ui import build_page
    market = build_page(app.HTML)
    assert market.count('id="qcAllRecordings"') == 1
    assert market.index('id="qcAllRecordings"') < market.index('class="action-card hdf5-actions"')
    choices=app.discover_machine_datasets('zerith')['datasets']
    assert choices[0]['path']==str(root) and choices[0]['episode_count']==1
    assert len(app.discover_lerobot_input_h5_paths(root))==1


def test_recursive_cli_reuses_reports_across_groups_and_runtime_reset(source,tmp_path,monkeypatch):
    import h5py
    import workbench
    from integrations import recording_tree
    root=tmp_path/'inference_recordings';root.mkdir()
    monkeypatch.setattr(config,'REAL_SOURCE_ROOT',root)
    monkeypatch.setattr(recording_tree,'REAL_SOURCE_ROOT',root)
    monkeypatch.setenv('DATAQC_REAL_ROOT',str(root))
    for group in ('first','second'):
        shutil.copytree(source,root/group/'same')
    runtime=tmp_path/'runtime'
    write_json(runtime/'config/settings.json',config.settings()|dict(vlm_enabled=False))
    app=workbench.load_legacy()
    cfg=app.derive_paths(dict(hdf5_root=str(root),robot_type='zerith',vlm_enabled=False))
    def run():
        cmd,cwd,env=app.qc_command(cfg);env['DATAQC_HOME']=str(runtime)
        env['DATAQC_REAL_ROOT']=str(root)
        done=subprocess.run(cmd,cwd=cwd,env=env,text=True,capture_output=True,timeout=60)
        assert done.returncode==0,done.stdout+done.stderr
        report_dir=Path(cmd[cmd.index('--output')+1])
        return done.stdout,read_json(report_dir/'batch_summary.json'),report_dir
    text,summary,out=run()
    assert '复用 0 条' in text
    assert {r['episode_id'] for r in summary['episodes']}=={'first/same','second/same'}
    assert all((out/name/'qc_report.json').is_file() for name in ('first/same','second/same'))
    # Even project-runtime cache loss must retain the dataset's completed reports.
    shutil.rmtree(runtime/'var',ignore_errors=True)
    text,summary,out=run()
    assert '复用 2 条' in text and all(r['execution']=='cached' for r in summary['episodes'])
    assert all(Path(read_json(p)['output']).is_relative_to(root/'.qc_reports') for p in (root/'.qc_reports/cache').glob('*/cli_result.json'))
    shutil.copytree(source,root/'third'/'same')
    text,summary,out=run()
    assert '发现 3 条 · 复用 2 条 · 新增/变化/未完成 1 条' in text
    with h5py.File(root/'first/same/episode.hdf5','r+') as f:f['action/arm/position'][10,0]=float('nan')
    text,summary,out=run()
    assert '发现 3 条 · 复用 2 条 · 新增/变化/未完成 1 条' in text
    assert next(r for r in summary['episodes'] if r['episode_id']=='first/same')['quality_grade']=='F'
    status=app.dataset_status(app.stringify_config(cfg))
    assert {r['episode_id'] for r in status['episodes']}=={'first/same','second/same','third/same'}
    assert all(r.get('qc_output') for r in status['episodes'])


def test_existing_project_report_is_adopted_without_rechecking(source,tmp_path,monkeypatch):
    from integrations.zerith_rules import manual_cache
    from dataqc.incremental import completed_report,policy
    root=tmp_path/'inference_recordings';episode=root/'group'/'episode1'
    shutil.copytree(source,episode)
    monkeypatch.setattr(config,'VAR',tmp_path/'old-runtime')
    monkeypatch.setattr(config,'REAL_SOURCE_ROOT',tmp_path/'unrelated')
    cfg=config.settings();old=manual_cache(episode,cfg)
    report=dict(inspection_policy=policy(cfg),execution='completed',quality_grade='F',
                raw_report={'checks':[{'key':'finite','status':'fail'}]},visual={})
    write_json(old/'manual_report.json',report)
    monkeypatch.setattr(config,'REAL_SOURCE_ROOT',root)
    new=manual_cache(episode,cfg)
    assert new.is_relative_to(root/'.qc_reports'/'cache')
    assert completed_report(new,cfg)==report and read_json(old/'manual_report.json')==report
    assert completed_report(new,cfg|dict(api_model='different-model')) is None
    report['execution']='incomplete';write_json(new/'manual_report.json',report)
    assert completed_report(new,cfg) is None
