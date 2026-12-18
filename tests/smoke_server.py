"""Temporary workbench with sample HTTP target for the optional browser test."""
import threading
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import app

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        server=app.create_server(8766,Path(folder)/'test.db')
        threading.Thread(target=server.serve_forever,daemon=True).start()
        agent=subprocess.Popen([sys.executable,'-B',str(ROOT/'examples'/'echo_agent.py')])
        try:
            subprocess.run(['node',str(ROOT/'tests'/'browser.cjs')],check=True,timeout=50)
        finally:
            server.shutdown()
            server.server_close()
            agent.terminate()
            agent.wait()
