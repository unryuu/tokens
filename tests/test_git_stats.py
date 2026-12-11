import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import git_stats


class GitStatsTests(unittest.TestCase):
    def test_dedup_author_year_third_party_and_external_project(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'project'; repo.mkdir()
            def run(*args, env=None):
                return subprocess.run(['git', '-C', str(repo), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            run('init', '-b', 'main')
            run('config', 'user.email', 'me@example.com')
            run('config', 'user.name', 'Me')
            (repo / 'src').mkdir()
            (repo / 'src/a.py').write_text('print(1)\nprint(2)\n', encoding='utf-8')
            (repo / 'src/copy.py').write_text('print(1)\nprint(2)\n', encoding='utf-8')
            (repo / 'uni_modules').mkdir()
            (repo / 'uni_modules/library.js').write_text('library();\n', encoding='utf-8')
            run('add', '.')
            env = dict(os.environ, GIT_AUTHOR_DATE='2026-01-01T00:30:00+08:00', GIT_COMMITTER_DATE='2026-01-01T00:30:00+08:00')
            run('commit', '-m', 'initial', env=env)
            clone = root / 'copy'
            subprocess.run(['git', 'clone', str(repo), str(clone)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            config = {'author_emails': ['me@example.com'], 'projects': [{'name':'A', 'path':str(repo)}, {'name':'copy', 'path':str(clone)}, {'name':'external', 'path':str(clone), 'include_code':False}]}
            now = dt.datetime(2026, 12, 12, tzinfo=git_stats.TZ)
            result = git_stats.collect(config, now)
            self.assertEqual(result['commits_by_year'], {'2026': 1})
            self.assertEqual(result['code_lines'], 2)
            self.assertEqual(result['projects'][0]['third_party_lines'], 1)
            self.assertEqual(result['projects'][1]['code_lines'], 0)
            self.assertFalse(result['errors'])
            (root / '.local').mkdir()
            (root / '.local/git-stats.json').write_text(json.dumps(config), encoding='utf-8')
            report = root / 'report'
            git_stats.write_report(root, report)
            self.assertIn('Git 年度统计', (report / 'Git年度统计.md').read_text(encoding='utf-8'))
            self.assertTrue((report / 'git-statistics.json').exists())

    def test_unconfigured_and_unreadable_project(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(git_stats.write_report(root, root / 'report'))
            result = git_stats.collect({'author_emails': [], 'projects': [{'path': str(root/'missing')}]})
            self.assertEqual(len(result['errors']), 1)

if __name__ == '__main__':
    unittest.main()
