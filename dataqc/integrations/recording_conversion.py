"""Run incremental source QC, then export that completed snapshot by grade."""
from pathlib import Path

from dataqc.io import fingerprint, read_json, write_json
from .manual_export import convert_step, direct_entries


def combined_step(app, cfg):
    cmd, cwd, env = app.qc_command(cfg)
    report_dir = Path(cmd[cmd.index('--output') + 1])

    def run(job):
        def check_stop():
            if job.get('stop_requested'):
                raise RuntimeError('已停止')
        check_stop()
        app.sync_manual_failures_step(cfg)(job)
        app.append_job(job, '先质检全部记录：复用未变化的完整报告，再按等级转 LeRobot。')
        code = app.run_process_for_job(job, cmd, cwd, env)
        check_stop()
        summary = read_json(report_dir / 'batch_summary.json')
        if code not in (0, 1) or not isinstance(summary, dict) or not isinstance(summary.get('episodes'), list):
            raise ValueError('质检进程未生成完整批次清单，未开始 LeRobot 转换')
        if Path(summary.get('input', '')).resolve() != Path(cfg['hdf5_root']).resolve():
            raise ValueError('质检清单与源目录不匹配，未开始转换')
        app.invalidate_status_cache()
        current = dict(cfg, qc_report_dir=str(report_dir))
        sources = {e['episode_id']: e for e in direct_entries(app, current)}
        entries, excluded = [], []
        for item in summary['episodes']:
            check_stop()
            episode = item['episode_id']
            try:
                if not item.get('ok'):
                    raise ValueError(item.get('error') or '质检执行失败')
                source = sources.get(episode)
                if source is None:
                    raise ValueError('质检后源记录已移除')
                report = read_json(Path(item['output']) / 'qc_report.json')
                if report.get('execution') not in ('completed', 'cached') or not report.get('quality_grade'):
                    raise ValueError('质检未完成，请重试或检查报告')
                if report.get('source_fingerprint') != fingerprint(source['episode_dir']):
                    raise ValueError('质检后源记录发生变化，下次点击将重新质检')
                entries.append(source)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                excluded.append(dict(episode=episode, error=str(exc), stage='source_qc'))
        # Preserve the exclusion list even if the export process later fails.
        write_json(report_dir / 'conversion_selection.json', dict(
            selected=[e['episode_id'] for e in entries], skipped=excluded))
        check_stop()
        app.append_job(job, f'质检完成：转换 {len(entries)} 条，暂不转换 {len(excluded)} 条；各等级均保留。')
        return convert_step(app, current, entries=entries,
                            source_qc_report=report_dir, excluded=excluded)(job)
    run.__name__ = '全部质检并转 LeRobot（复用质检报告）'
    return run
