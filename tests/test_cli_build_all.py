from __future__ import annotations

from pathlib import Path

from srtspeak.cli import build_parser, cmd_build_all


def test_build_all_validates_every_srt_before_building(tmp_path, monkeypatch, capsys):
    first = tmp_path / 'first.srt'
    first.write_text('1\n00:00:00,000 --> 00:00:01,000\nhello\n', encoding='utf-8')
    missing = tmp_path / 'missing.srt'
    args = build_parser().parse_args(
        [
            'build-all',
            '--map',
            f'en={first}',
            '--map',
            f'ja={missing}',
            '--dry-run',
            '--out',
            str(tmp_path / 'out'),
        ]
    )
    builds = []
    monkeypatch.setattr('srtspeak.cli._build_one', lambda **kwargs: builds.append(kwargs))

    assert cmd_build_all(args) == 2
    assert builds == []
    assert f'SRT not found for ja: {missing}' in capsys.readouterr().err
