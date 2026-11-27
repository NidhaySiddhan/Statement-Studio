import csv
import io
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.core import amount_paise,normalize,parse_csv,recurring

TEXT='Date,Description,Debit,Credit\n01/10/2026,Grocery,1250.50,\n02/10/2026,Salary,,20000\n01/10/2026,Grocery,1250.50,\n31/02/2026,Bad date,50,\n03/10/2026,Both,50,50\n'
MAPPING={'date':'Date','description':'Description','debit':'Debit','credit':'Credit'}

class Rules(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(amount_paise('₹ 1,23,456.78'),12345678)
        self.assertEqual(amount_paise('1,234,567.89'),123456789)
        self.assertEqual(amount_paise('0.01'),1)
        for x in ('1,5','-2','NaN','Infinity','1.111','1e4','100000000.01'):
            with self.subTest(x=x),self.assertRaises(ValueError):amount_paise(x)
    def test_mapping_dates_and_duplicate(self):
        rows=normalize(TEXT,MAPPING,'DMY','Main')
        self.assertEqual([r['valid'] for r in rows],[True,True,True,False,False])
        self.assertTrue(rows[2]['duplicate'])
        self.assertEqual(rows[0]['amount'],125050)
        self.assertEqual(rows[1]['kind'],'credit')
        self.assertEqual(normalize(TEXT,MAPPING,'MDY','Main')[0]['date'],'2026-01-10')
    def test_bad_mapping(self):
        for mapping in ({},{**MAPPING,'credit':'Debit'},{**MAPPING,'date':'Missing'}):
            with self.assertRaises(ValueError):normalize(TEXT,mapping,'DMY','Main')
    def test_headers_and_csv(self):
        with self.assertRaises(ValueError):parse_csv('Date,Date\na,b')
        headers,rows=parse_csv('\ufeffDate;Description;Debit;Credit\n01/10/2026;"a;b";1;\n')
        self.assertEqual(rows[0][1],'a;b')
        r=normalize('Date,Description,Debit,Credit\n01/10/2026,Too,many,fields,here',MAPPING,'DMY','Main')
        self.assertFalse(r[0]['valid'])
    def test_recurring_is_only_a_suggestion(self):
        rows=[{'account':'Main','description':'Stream','amount':49900,'kind':'debit','date':d} for d in ['2026-08-02','2026-09-02','2026-10-02']]
        self.assertEqual(recurring(rows)[0]['occurrences'],3)
        self.assertEqual(recurring([{**r,'kind':'credit'} for r in rows]),[])

class API(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.client=TestClient(create_app(self.tmp.name),base_url='http://127.0.0.1:8000')
        self.body={'text':TEXT,'mapping':MAPPING,'date_format':'DMY','account':'Main','selected':[2,3],'filename':'test.csv','request_id':'test-request-0001'}
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def state(self,scope='personal'):return self.client.get('/api/state',params={'workspace':scope}).json()
    def imported(self):
        r=self.client.post('/api/import',json=self.body);self.assertEqual(r.status_code,200,r.text);return r.json()
    def ledger(self,**changes):
        body={'account':'Main','date':'2026-10-01','description':'Grocery','amount':'1250.50','kind':'debit',**changes}
        response=self.client.post('/api/ledger',json=body);self.assertEqual(response.status_code,200,response.text);return response.json()['id']
    def test_import_preview_and_persistence(self):
        r=self.client.post('/api/inspect',json={'text':TEXT});self.assertEqual(r.json()['mapping'],MAPPING)
        p=self.client.post('/api/preview',json=self.body);self.assertEqual(len(p.json()['rows']),5)
        self.assertEqual(len(self.state()['statements']),0)
        self.assertEqual(self.imported()['imported'],2)
        other=TestClient(create_app(self.tmp.name),base_url='http://127.0.0.1:8000')
        self.assertEqual(len(other.get('/api/state').json()['statements']),2);other.close()
    def test_idempotency_and_duplicate_recheck(self):
        first=self.imported();self.assertEqual(self.imported(),first)
        body={**self.body,'request_id':'test-request-0002','selected':[2,3,4]}
        result=self.client.post('/api/import',json=body).json()
        self.assertEqual(result['imported'],0);self.assertEqual(result['skipped_duplicates'],3)
        body.update(request_id='test-request-0003',include_duplicates=True)
        self.assertEqual(self.client.post('/api/import',json=body).json()['imported'],3)
        self.assertEqual(len(self.state()['statements']),5)
        self.assertEqual(self.client.post('/api/import',json={**self.body,'account':'Changed'}).status_code,409)
    def test_invalid_selection_is_atomic(self):
        response=self.client.post('/api/import',json={**self.body,'selected':[2,5]})
        self.assertEqual(response.status_code,400);self.assertEqual(self.state()['statements'],[]);self.assertEqual(self.state()['imports'],[])
    def test_reconciliation_and_unmatch(self):
        self.imported();entry=self.ledger();statement=next(r for r in self.state()['statements'] if r['kind']=='debit')
        result=self.client.get(f"/api/candidates/{statement['id']}").json();self.assertEqual(result[0]['id'],entry)
        match={'statement_id':statement['id'],'ledger_id':entry}
        self.assertEqual(self.client.post('/api/matches',json=match).status_code,200)
        self.assertEqual(self.client.post('/api/matches',json=match).status_code,409)
        self.assertEqual(self.client.delete(f'/api/ledger/{entry}').status_code,409)
        self.assertEqual(self.client.delete(f"/api/matches/{statement['id']}").status_code,200)
        self.assertEqual(self.client.delete(f'/api/ledger/{entry}').status_code,200)
    def test_wrong_direction_account_amount_and_date(self):
        self.imported();statement=next(r for r in self.state()['statements'] if r['kind']=='debit')
        for changes in ({'kind':'credit'},{'account':'Other'},{'amount':'1250.51'},{'date':'2026-10-05'}):
            entry=self.ledger(**changes)
            self.assertEqual(self.client.post('/api/matches',json={'statement_id':statement['id'],'ledger_id':entry}).status_code,409)
    def test_one_statement_cannot_match_twice(self):
        self.imported();a=self.ledger();b=self.ledger();sid=next(r['id'] for r in self.state()['statements'] if r['kind']=='debit')
        self.assertEqual(self.client.post('/api/matches',json={'statement_id':sid,'ledger_id':a}).status_code,200)
        self.assertEqual(self.client.post('/api/matches',json={'statement_id':sid,'ledger_id':b}).status_code,409)
    def test_remove_import_keeps_ledger(self):
        self.imported();entry=self.ledger();sid=next(r['id'] for r in self.state()['statements'] if r['kind']=='debit')
        self.client.post('/api/matches',json={'statement_id':sid,'ledger_id':entry})
        self.client.delete('/api/imports/test-request-0001')
        state=self.state();self.assertEqual(state['statements'],[]);self.assertIsNone(state['ledger'][0]['statement_id'])
    def test_edit_ledger_validation(self):
        entry=self.ledger();body={'account':'Main','date':'2026-10-01','description':'Edited','amount':'30','kind':'debit'}
        self.assertEqual(self.client.put(f'/api/ledger/{entry}',json=body).status_code,200)
        self.assertEqual(self.state()['ledger'][0]['amount'],3000)
        self.assertEqual(self.client.put(f'/api/ledger/{entry}',json={**body,'amount':'-1'}).status_code,400)
        self.assertEqual(self.state()['ledger'][0]['amount'],3000)
    def test_demo_separate_from_personal(self):
        self.imported();before=self.state();demo=self.state('demo');self.assertGreater(len(demo['statements']),0)
        self.client.post('/api/demo/reset');self.assertEqual(self.state(),before)
    def test_export_and_formula_neutralisation(self):
        self.ledger(description='=SUM(A1:A3)')
        rows=list(csv.reader(io.StringIO(self.client.get('/api/report').text)))
        self.assertTrue(rows[1][4].startswith("'="));self.assertEqual(rows[1][7],'unmatched')
        self.assertEqual(self.client.get('/api/backup').json()['version'],1)
    def test_security_and_bad_input(self):
        self.assertEqual(self.client.get('/api/state?workspace=../../bad').status_code,422)
        self.assertEqual(self.client.post('/api/inspect',json={'text':TEXT},headers={'origin':'https://evil.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/state',headers={'host':'evil.example'}).status_code,403)
        self.assertEqual(self.client.post('/api/import',json={**self.body,'selected':[True]}).status_code,422)
        self.assertEqual(self.client.post('/api/inspect',content=b'x'*(6*1024*1024+1)).status_code,413)
    def test_zero_and_blank_rejected(self):
        for description,amount in [(' ','1'),('valid','0')]:
            self.assertEqual(self.client.post('/api/ledger',json={'account':'Main','date':'2026-10-01','description':description,'amount':amount,'kind':'debit'}).status_code,400)

if __name__=='__main__':unittest.main()
