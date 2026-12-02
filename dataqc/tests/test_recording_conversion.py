import shutil
import subprocess
from pathlib import Path

import pytest
from dataqc import config
from dataqc.io import read_json, write_json
from integrations.recording_conversion import combined_step
from integrations.manual_export import direct_entries
from test_pipeline import source


def setup_app(tmp_path, monkeypatch):
    import workbench
    from integrations import recording_tree
    root = tmp_path/'inference_recordings'
    root.mkdir()
    monkeypatch.setattr(config, 'REAL_SOURCE_ROOT', root)
    monkeypatch.setattr(recording_tree, 'REAL_SOURCE_ROOT', root)
    monkeypatch.setenv('DATAQC_REAL_ROOT', str(root))
    app = workbench.load_legacy()
    cfg = app.derive_paths(dict(stage='qc_lerobot', hdf5_root=str(root), robot_type='zerith'))
    assert cfg['lerobot_root'] == root.parent/'lerobot'
    assert 'id="qcAllToLerobot"' in app.HTML
    cfg.pop('lerobot_workers', None)
    cfg['lerobot_cuda'] = False
    return app, cfg, root


def test_combined_real_qc_cached_rerun_and_export_nested_grades(source,tmp_path,monkeypatch):
    app,cfg,root = setup_app(tmp_path,monkeypatch)
    for group in ('first','second'):shutil.copytree(source, root/group/'same')
    runtime=tmp_path/'runtime'
    write_json(runtime/'config/settings.json',config.settings()|dict(vlm_enabled=False))
    original_status=app.dataset_status
    def status(payload):
        result=original_status(payload)
        for row in result['episodes']:
            row['manual_quality_grade']='A' if row['episode_id']=='first/same' else 'F'
        return result
    monkeypatch.setattr(app,'dataset_status',status)
    assert {e['episode_id']:e['quality_grade'] for e in direct_entries(app,cfg)}=={'first/same':'A','second/same':'F'}
    logs=[]
    monkeypatch.setattr(app,'append_job',lambda job,text:logs.append(text))
    def process(job,cmd,cwd,env):
        env=dict(env,DATAQC_HOME=str(runtime),DATAQC_REAL_ROOT=str(root))
        result=subprocess.run(cmd,cwd=cwd,env=env,text=True,capture_output=True,timeout=90)
        logs.append(result.stdout+result.stderr)
        return result.returncode
    monkeypatch.setattr(app,'run_process_for_job',process)
    for attempt in range(2):
        if attempt:cfg['lerobot_workers']=1
        result=combined_step(app,cfg)({})
        assert result['completed']==2 and not result['skipped']
        for grade,name in (('A','first/same'),('F','second/same')):
            output=app.lerobot_grade_dataset_dir(cfg,grade)
            mapping=read_json(output/'meta/episode_name_mapping.json')
            assert mapping['source_quality_check']=='completed'
            assert mapping['episodes'][0]['source_episode_name']==name
            assert mapping['episodes'][0]['quality_grade']==grade
        assert (Path(result['source_qc_report'])/'conversion_report.json').is_file()
    assert any('复用 2 条' in log for log in logs)
    assert list((cfg['lerobot_root']/cfg['repo_id']).glob('A.previous-*'))


@pytest.mark.parametrize('mode',['partial','stopped','crashed','changed'])
def test_combined_partial_failure_and_stop(source,tmp_path,monkeypatch,mode):
    from dataqc.io import fingerprint
    from integrations import recording_conversion
    app,cfg,root=setup_app(tmp_path,monkeypatch)
    good=root/'group'/'good';shutil.copytree(source,good)
    out=root/'.qc_reports'/'fake'
    monkeypatch.setattr(app,'qc_command',lambda cfg:(['qc','--output',str(out)],root,{}))
    monkeypatch.setattr(app,'append_job',lambda *a:None)
    monkeypatch.setattr(app,'sync_manual_failures_step',lambda cfg:lambda job:None)
    monkeypatch.setattr(recording_conversion,'direct_entries',lambda *a:[dict(episode_id='group/good',episode_dir=good,quality_grade='F')])
    called=[]
    def convert(app,cfg,**kwargs):
        called.append(kwargs)
        return lambda job:kwargs
    monkeypatch.setattr(recording_conversion,'convert_step',convert)
    def process(job,*a):
        if mode=='stopped':job['stop_requested']=True
        if mode=='crashed':return 2
        write_json(out/'good/qc_report.json',dict(execution='completed',quality_grade='F',source_fingerprint=fingerprint(good)))
        write_json(out/'batch_summary.json',dict(input=str(root),episodes=[
            dict(episode_id='group/good',ok=True,output=str(out/'good')),
            dict(episode_id='group/bad',ok=False,error='broken HDF5')]))
        if mode=='changed':(good/'review.json').write_text('{}')
        return 1
    monkeypatch.setattr(app,'run_process_for_job',process)
    if mode=='partial':
        result=combined_step(app,cfg)({})
        assert len(result['entries'])==1 and result['entries'][0]['quality_grade']=='F'
        assert result['excluded']==[dict(episode='group/bad',error='broken HDF5',stage='source_qc')]
    elif mode=='changed':
        result=combined_step(app,cfg)({})
        assert not result['entries'] and len(result['excluded'])==2
        assert '发生变化' in result['excluded'][0]['error']
    else:
        with pytest.raises((RuntimeError,ValueError)):combined_step(app,cfg)({})
        assert not called
