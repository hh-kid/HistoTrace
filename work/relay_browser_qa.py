from datetime import UTC, datetime
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy import create_engine, delete, make_url
import uvicorn

root = Path.cwd()
backend = root / 'backend'
sys.path[:0] = [str(backend), str(root / 'outputs' / 'pathology-v3-integration')]
uri = make_url(dotenv_values(backend / '.env')['PATHOLOGY_DATABASE_URL'])
run_id = uuid4().hex[:12]
check_nexent = '--nexent' in sys.argv
check_evolution = '--evolution' in sys.argv
check_vision = '--vision' in sys.argv
schema = 'workflow_qa_' + run_id
engine = create_engine(uri, hide_parameters=True)
if not check_nexent or check_evolution:
    with engine.begin() as db:
        db.exec_driver_sql(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)).as_string())
account_ids = {}
try:
    with TemporaryDirectory(dir=root / 'work', prefix='workflow-qa-') as private_dir:
        os.environ.update(
            PATHOLOGY_DATABASE_URL=(uri.update_query_dict({'options': '-csearch_path=' + schema + ',public'})
                                    if check_evolution and check_nexent else uri if check_nexent else
                                    uri.update_query_dict({'options': '-csearch_path=' + schema})).render_as_string(hide_password=False),
            PATHOLOGY_CASE_DOCUMENT_DIR=private_dir,
            PATHOLOGY_EMAIL_MODE='local',
            PADDLE_PDX_CACHE_HOME=os.environ.get('PADDLE_PDX_CACHE_HOME', str(root / '.paddle-cache')),
            PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK='True',
        )
        if not check_nexent:
            subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], cwd=backend, check=True)
        from app.db import SessionLocal, engine as workflow_engine
        from app.models import Account, CaseOntologyRelease, CaseRecord, DoctorApplication
        from app.registration import password_hasher
        from serve import app
        if check_evolution:
            import openpyxl
            source = next((root / 'outputs').glob('*/交接清单.xlsx'))
            workbook = openpyxl.load_workbook(source)
            assert workbook.active['F7'].value == '接收病理号'
            workbook.active['F7'] = '受理病理编号（院内）'
            sample = Path(private_dir) / '新模板交接清单.xlsx'
            workbook.save(sample)
            if check_nexent:
                CaseOntologyRelease.__table__.create(workflow_engine)
        if check_nexent and os.getenv('RELAY_QA_DIAG') == '1':
            import json
            from urllib.request import Request, urlopen
            from app import case_extractions, document_review_mcp

            def publish_and_probe(*args):
                ticket = document_review_mcp.publish_evidence(*args)
                ticket_file = document_review_mcp.ticket_path(ticket)
                try:
                    token = (document_review_mcp.PUBLIC_DATA / 'token').read_text(encoding='ascii').strip()
                    request = Request('http://127.0.0.1:8021/mcp', json.dumps({
                        'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                        'params': {'name': document_review_mcp.TOOL, 'arguments': {'ticket': ticket}},
                    }).encode(), {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                                  'Accept': 'application/json, text/event-stream'})
                    with urlopen(request, timeout=10) as response:
                        result = json.load(response)['result']
                        content = result.get('structuredContent') or json.loads(result['content'][0]['text'])
                        assert content.get('status') == 'ok'
                        print('PASS running MCP reads the authorized snapshot', flush=True)
                except Exception:
                    ticket_file.unlink(missing_ok=True)
                    raise
                return ticket

            case_extractions.publish_evidence = publish_and_probe
        password = 'Qa1!' + secrets.token_urlsafe(20)
        password_hash = password_hasher.hash(password)
        with SessionLocal.begin() as db:
            accounts = {}
            for role in ('admin', 'patient', 'doctor'):
                account = Account(email=f'{role}-workflow-{run_id}@example.com', password_hash=password_hash,
                                  role=role, email_verified_at=datetime.now(UTC))
                accounts[role] = account
                db.add(account)
            db.flush()
            account_ids = {role: account.id for role, account in accounts.items()}
            db.add(DoctorApplication(account_id=accounts['doctor'].id, status='approved',
                                     full_name='联调医生', hospital='联调医院', department='病理科',
                                     license_number='WORKFLOW-QA', reviewed_at=datetime.now(UTC),
                                     reviewed_by=accounts['admin'].id))
        import threading
        import time
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8106, log_level='warning', access_log=False))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.1)
            assert server.started
            result = subprocess.run(['node', str(root / 'work' / 'relay_browser_qa.cjs')],
                                    env={**os.environ, 'RELAY_QA_PASSWORD': password, 'RELAY_QA_RUN_ID': run_id,
                                         'RELAY_QA_CHECK_NEXENT': '1' if check_nexent else '0',
                                         'RELAY_QA_CHECK_VISION': '1' if check_vision else '0',
                                         'RELAY_QA_SKIP_CHAT': '1' if check_vision else '0',
                                         'RELAY_QA_VISION_CASES': os.getenv('RELAY_QA_VISION_CASES', 'public-slide,public-report-page'),
                                         'RELAY_QA_EVOLUTION_FILE': str(sample) if check_evolution else ''})
            if result.returncode:
                raise SystemExit(result.returncode)
        finally:
            server.should_exit = True
            thread.join(10)
finally:
    if check_nexent:
        if account_ids:
            with SessionLocal.begin() as db:
                db.execute(delete(CaseRecord).where(CaseRecord.patient_id == account_ids['patient']))
                db.execute(delete(DoctorApplication).where(DoctorApplication.account_id == account_ids['doctor']))
                db.execute(delete(Account).where(Account.id.in_(account_ids.values())))
    if not check_nexent or check_evolution:
        with engine.begin() as db:
            db.exec_driver_sql(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)).as_string())

