import json, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
s = open('state/ashby_indexjs.js', encoding='utf-8').read()
B = chr(92)      # backslash
BT = chr(96)     # backtick
marker = '{' + B + '"kind' + B + '":"' + B + 'Document' + B + '"'
found = s.find(marker)
print("marker hits:", s.count(marker), "first at", found)
docs = []
pos = 0
while True:
    i = s.find(marker, pos)
    if i < 0:
        break
    j = s.find(BT, i)
    if j < 0:
        break
    raw = s[i:j]
    txt = raw.replace(B + '"', '"')
    try:
        docs.append(json.loads(txt))
    except Exception as e:
        print("fail", i, str(e)[:80])
    pos = j + 1
print("docs parsed:", len(docs))
out = []
for obj in docs:
    for defn in obj.get('definitions', []):
        if defn.get('kind') == 'OperationDefinition':
            nm = (defn.get('name') or {}).get('value')
            fields = []
            for sel in defn.get('selectionSet', {}).get('selections', []):
                fields.append(sel.get('alias') or (sel.get('name') or {}).get('value'))
            vars_ = [v['variable']['name']['value'] for v in defn.get('variableDefinitions', []) or []]
            print(f" {defn.get('operation'):9} {nm}  fields={fields}")
            if vars_:
                print("    vars:", vars_)
            out.append(obj)
json.dump(out, open('state/ashby_ops.json', 'w'))
