"""Pruebas del sandbox y de la comparación numérica (sin API). Ejecutar: python tests/test_sandbox.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.compare import compare, parse_reported  # noqa: E402
from reviewer.sandbox import run_python  # noqa: E402


def test_compare():
    assert parse_reported("4.1%") == (4.1, 1)
    assert parse_reported("12,345") == (12345.0, 0)
    assert parse_reported("−0.25") == (-0.25, 2)
    assert compare("0.85", "approx", 0.8549)[0] == "reproduced"
    assert compare("0.85", "approx", 0.8551)[0] == "mismatch"
    assert compare("4%", "approx", 4.4)[0] == "reproduced"
    assert compare("4%", "approx", 4.6)[0] == "mismatch"
    assert compare("<0.001", "less_than", 0.0004)[0] == "reproduced"
    assert compare("<0.001", "less_than", 0.002)[0] == "mismatch"
    assert compare("12", "approx", None)[0] == "inconclusive"
    assert compare("n/a", "approx", 1.0)[0] == "inconclusive"


def test_sandbox():
    tmp = tempfile.mkdtemp()
    data = os.path.join(tmp, "t.csv")
    open(data, "w").write("a,b\n1,2\n3,4\n")
    secret = os.path.join(tmp, "secret.txt")   # fuera de la carpeta de trabajo
    open(secret, "w").write("TOP SECRET")
    kw = dict(timeout_s=30, memory_mb=1500)

    r = run_python("import pandas as pd\ndf=pd.read_csv('data/t.csv')\nprint('SUM', int(df.b.sum()))", {"data/t.csv": data}, **kw)
    assert r.ok and "SUM 6" in r.stdout, (r.stdout, r.stderr)
    # no puede modificar la copia de datos
    r = run_python("open('data/t.csv','w').write('x')", {"data/t.csv": data}, **kw)
    assert not r.ok and "sandbox" in r.stderr
    assert open(data).read().startswith("a,b")
    # escribir fuera de ./out
    r = run_python(f"open(r'{os.path.join(tmp, 'evil.txt')}','w').write('x')", {}, **kw)
    assert not r.ok and not os.path.exists(os.path.join(tmp, "evil.txt"))
    # sí puede escribir en ./out
    assert run_python("open('out/ok.txt','w').write('x')", {}, **kw).ok
    # leer archivos ajenos
    r = run_python(f"print(open(r'{secret}').read())", {}, **kw)
    assert not r.ok and "TOP SECRET" not in r.stdout
    # procesos y red
    assert not run_python("import os; os.system('echo hi')", {}, **kw).ok
    assert not run_python("import subprocess; subprocess.run(['cmd','/c','echo','hi'])", {}, **kw).ok
    assert not run_python("import socket; socket.create_connection(('example.com',80),2)", {}, **kw).ok
    # la clave no se hereda
    os.environ["GEMINI_API_KEY"] = "SHOULD-NOT-LEAK"
    r = run_python("import os; print('KEY', os.environ.get('GEMINI_API_KEY'))", {}, **kw)
    assert "KEY None" in r.stdout, r.stdout
    # límite de tiempo
    r = run_python("while True: pass", {}, timeout_s=3, memory_mb=1500)
    assert r.timed_out and not r.ok
    # límite de memoria
    r = run_python("x=bytearray(900*1024*1024)\nimport time; time.sleep(5)", {}, timeout_s=30, memory_mb=300)
    assert r.memory_killed, (r.returncode, r.stderr[-200:])


def test_excel():
    import openpyxl
    from reviewer.reproduce import _excel_cell
    from reviewer.sources import PaperBundle

    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "t.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S1"
    ws.append(["grp", "val"])
    ws.append(["a", 3.5])
    ws.append(["b", 4.5])
    wb.save(path)
    r = run_python("import pandas as pd\ndf=pd.read_excel('data/t.xlsx', sheet_name='S1')\nprint('MEAN', df.val.mean())",
                   {"data/t.xlsx": path}, timeout_s=60, memory_mb=1500)
    assert r.ok and "MEAN 4.0" in r.stdout, (r.stdout, r.stderr[-300:])
    os.makedirs(os.path.join(tmp, "data"), exist_ok=True)
    os.replace(path, os.path.join(tmp, "data", "t.xlsx"))
    c = _excel_cell(PaperBundle("t", tmp, [], []), "data/t.xlsx", "S1", "b3", "supports")
    assert c and c.quote == "4.5" and c.unit_id == "S1!B3", c


if __name__ == "__main__":
    test_excel()
    print("OK: excel")
    test_compare()
    print("OK: comparación")
    test_sandbox()
    print("OK: sandbox")
