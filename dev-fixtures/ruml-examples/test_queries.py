"""Limited offline test evaluator for the exact JSONata constructs in these fixtures.
Not a RUML runtime or complete JSONata implementation. pip install lark
"""
import json
from pathlib import Path
from lark import Lark, Tree, Token

BASE = Path(__file__).resolve().parent
PARSER = Lark(r'''
?start: conditional
?conditional: conjunction "?" conditional ":" conditional -> choose
            | conjunction
?conjunction: comparison ("and" comparison)* -> conjunction
?comparison: product ">=" product -> ge
           | product "<=" product -> le
           | product "in" product -> member
           | product
?product: atom ("*" atom)* -> product
?atom: "(" conditional ")"
     | "$exists" "(" conditional ")" -> exists
     | "$max" "(" conditional ")" -> maximum
     | "[" [conditional ("," conditional)*] "]" -> array
     | "true" -> true
     | "null" -> null
     | NUMBER -> number
     | ESCAPED_STRING -> string
     | CNAME -> field
%import common.CNAME
%import common.NUMBER
%import common.ESCAPED_STRING
%import common.WS
%ignore WS
''', parser='lalr', maybe_placeholders=False)
MISSING = object()
def evaluate(tree, data):
    op, c = tree.data, tree.children
    ev = lambda node: evaluate(node, data)
    if op == 'field': return data.get(str(c[0]), MISSING)
    if op == 'number': return float(c[0])
    if op == 'string': return json.loads(str(c[0]))
    if op == 'true': return True
    if op == 'null': return None
    if op == 'choose': return ev(c[1]) if ev(c[0]) else ev(c[2])
    if op == 'exists': return ev(c[0]) is not MISSING
    if op == 'maximum': return max(ev(c[0]))
    if op == 'array': return [ev(x) for x in c]
    if op == 'conjunction': return ev(c[0]) if len(c)==1 else all(ev(x) for x in c)
    if op == 'product':
        result = ev(c[0])
        for x in c[1:]: result *= ev(x)
        return result
    if op == 'ge': return ev(c[0]) >= ev(c[1])
    if op == 'le': return ev(c[0]) <= ev(c[1])
    if op == 'member': return ev(c[0]) in ev(c[1])
    raise ValueError(f'Unsupported expression: {op}')

def run_rule(doc, data):
    nodes = doc['rulemap']['nodes']; results = {}
    def visit(key):
        node = nodes[key]
        if 'children' in node:
            if node['operator'] != 'AND': raise ValueError('Unsupported operator')
            vals = [visit(child) for child in node['children']]
            status = 'false' if 'false' in vals else 'undefined' if 'undefined' in vals else 'true'
        else:
            query = next(x['payload']['expression'] for x in node['capabilities'] if x['id']=='ruml:query')
            value = evaluate(PARSER.parse(query), data)
            status = 'true' if value is True else 'false' if value is False else 'undefined'
        results[key] = status
        return status
    return visit('1'), results

if __name__=='__main__':
    cases = json.loads((BASE/'cases.json').read_text())
    report=[]
    for case in cases:
        doc=json.loads((BASE/case['rule']).read_text())
        actual,nodes=run_rule(doc,case['input'])
        report.append({'case':case['id'],'expected':case['expected'],'actual':actual,'passed':actual==case['expected'],'nodes':nodes})
        print(f"{case['id']:32} expected={case['expected']:9} actual={actual:9} {'PASS' if actual==case['expected'] else 'FAIL'}")
    print(f"{sum(x['passed'] for x in report)}/{len(report)} passed (offline expression/AND tests, not RUML runtime)")
    (BASE/'offline-results.json').write_text(json.dumps(report,indent=2)+'\n')
    raise SystemExit(0 if all(x['passed'] for x in report) else 1)
