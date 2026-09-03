import re

def move(path, start_marker):
    s = open(path).read()
    i = s.index(start_marker)
    j = s.index("\n@router.", i + 10) + 1
    block = s[i:j]
    s = s[:i] + s[j:]
    anchor = re.search(r"^router = APIRouter\(\)\n", s, re.M)
    pos = anchor.end()
    s = s[:pos] + "\n" + block + open(path).read()[0:0] + s[pos:]
    open(path, "w").write(s)
    print("moved", start_marker, "in", path)

move("routes/employees.py", '@router.get("/employees/exits")')
move("routes/notices.py", '@router.get("/notices/unread-count")')
