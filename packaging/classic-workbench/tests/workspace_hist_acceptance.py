"""Start an isolated HIST server and verify the packaged native Workbench."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from workspace_live_acceptance import (SERVER, BASEDIR, BIN, SHELL, MIGRATION, Fixture,
    query, require, execute, backend_certificate, ENVIRONMENT, collect_native_probe,
    preserve_diagnostics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--mysqld', type=Path, required=True)
    parser.add_argument('--basedir', type=Path, default=BASEDIR)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    runtime = args.runtime.resolve(strict=True)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    fixture = Fixture(args.mysqld.resolve(strict=True), BIN / 'mysql.exe', args.basedir, SHELL, None)

    def bootstrap(instance):
        history = SERVER / 'compatibility/history'
        for file in ('hist_catalog.sql', 'hist_plans.sql', 'hist_events.sql'):
            execute(instance, (history / file).read_text(encoding='utf-8'))

    with fixture.scratch('workbench-hist') as root:
        cert = backend_certificate(MIGRATION / 'toolchain/openssl-firedaemon/x64/bin/openssl.exe', root, 'cert')
        options = ('--sdp-hist-sql=ON', '--sdp-hist-schemas=fixture_hist', '--sdp-hist-local-binlog=ON',
                   f'--log-bin={root / "log"}', '--gtid-mode=ON', '--enforce-gtid-consistency=ON')
        with fixture.disposable(root / 'server', tls_dir=cert, bootstrap=bootstrap, server_options=options) as instance:
            require(query(instance, 'SELECT @@log_bin,@@gtid_mode,@@binlog_format') == '1\tON\tROW',
                    'Expected the local ROW/GTID profile used by Workbench')
            execute(instance, """CREATE SCHEMA fixture_hist;
                CREATE TABLE fixture_hist.items(id BIGINT PRIMARY KEY,n INT) ENGINE=InnoDB;
                CREATE USER ui_viewer@localhost IDENTIFIED BY '' REQUIRE SSL;
                GRANT ALL ON sdp_hist.* TO ui_viewer@localhost;
                GRANT ALL ON fixture_hist.* TO ui_viewer@localhost;
                GRANT PROCESS ON *.* TO ui_viewer@localhost;
                GRANT SELECT ON performance_schema.global_variables TO ui_viewer@localhost;
                INSERT INTO fixture_hist.items VALUES(1,10);
                UPDATE fixture_hist.items SET n=20 WHERE id=1;
            """)
            server_uuid, port = query(instance, 'SELECT @@server_uuid,@@port').split('\t')
            last = json.loads(query(instance, 'HIST LAST;'))
            profile = root / 'profile'
            profile.mkdir()
            temporary = root / 'tmp'
            temporary.mkdir()
            result = root / 'result.json'
            config = root / 'config.json'
            config.write_text(json.dumps(dict(fixture='sdp-workspace-release-v1', uuid=server_uuid,
                port=int(port), result=str(result), profile=str(profile), ca=str(cert / 'ca.pem'),
                row_id=last['changes'][0]['row_id'])), encoding='utf-8')
            environment = {k: v for k, v in os.environ.items() if k.upper() in ENVIRONMENT}
            environment.update(TEMP=str(temporary), TMP=str(temporary))
            environment['SDP_WORKSPACE_LIVE_CONFIG'] = str(config)
            environment['PATH'] = str(runtime) + os.pathsep + environment.get('PATH', '')
            command = [str(runtime / 'StarDataParadise.exe'), '--configdir=' + str(profile)]
            hidden = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                with output.with_suffix('.profile.log').open('wb') as log:
                    preparation = subprocess.run([*command, '--run-script=' + str(Path(__file__).with_name('workspace_live_profile.py').resolve()),
                        '--quit-when-done'], cwd=runtime, env=environment, stdin=subprocess.DEVNULL, stdout=log,
                        stderr=subprocess.STDOUT, timeout=90, creationflags=hidden)
                require(preparation.returncode == 0 and (profile / 'connections.xml').is_file(), 'Isolated user profile creation failed')
                probe = str(Path(__file__).with_name('workspace_hist_probe.py').resolve())
                code = f"exec(compile(open({probe!r}, encoding='utf-8').read(), {probe!r}, 'exec'))"
                with output.with_suffix('.process.log').open('wb') as log:
                    process = subprocess.Popen([*command, '--query=Workbench release fixture', '--run-python=' + code,
                        '--quit-when-done'], cwd=runtime, env=environment, stdin=subprocess.DEVNULL, stdout=log,
                        stderr=subprocess.STDOUT, creationflags=hidden)
                    value = collect_native_probe(process, result, output, 120)
                require(query(instance, 'SELECT n FROM fixture_hist.items WHERE id=1') == '20', 'Final native restore row differs')
                output.write_text(json.dumps(value, indent=2), encoding='utf-8')
                print('PASS packaged Workbench HIST graph, main-session typed diff and native preview/apply revert/restore', flush=True)
            finally:
                preserve_diagnostics(profile, result, output)


if __name__ == '__main__':
    main()
