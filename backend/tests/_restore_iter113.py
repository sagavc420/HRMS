import os, requests
B = os.environ['REACT_APP_BACKEND_URL'].rstrip('/')
s = requests.Session()
j = s.post(B + '/api/auth/login', json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}).json()
s.headers['Authorization'] = 'Bearer ' + (j.get('token') or j.get('access_token'))
lst = s.get(B + '/api/salary-excel-templates').json()
lst = lst if isinstance(lst, list) else lst.get('templates', [])
t = [x for x in lst if x['template_id'] == 'tmpl_fixture_test2'][0]
cols = []
for c in t['columns']:
    c = dict(c)
    if c['col_letter'] == 'H':
        c['formula'] = '=G2'
    cols.append({k: c.get(k) for k in ['index', 'col_letter', 'header', 'kind', 'field_key', 'formula', 'constant', 'sample', 'role']})
body = {"name": t['name'], "description": t.get('description', ''), "entity_ids": t.get('entity_ids', []),
        "priority": t.get('priority', 0), "applies_to": t['applies_to'], "columns": cols}
print('unlock', s.post(B + '/api/salary-excel-templates/tmpl_fixture_test2/unlock').status_code)
print('put', s.put(B + '/api/salary-excel-templates/tmpl_fixture_test2', json=body).status_code)
print('lock', s.post(B + '/api/salary-excel-templates/tmpl_fixture_test2/lock').status_code)
r = s.post(B + '/api/salary-excel-templates/payroll-edit/PAY_FIX27', json={"edits": {"D": 23000, "G": 30000}, "dry_run": False, "persist_to_master": False})
print('edit restore', r.status_code)
d = s.get(B + '/api/salary-excel-templates/payroll-edit/PAY_FIX27').json()
print('edits now', d.get('edits'), [(c['col_letter'], c['value']) for c in d['columns']])
