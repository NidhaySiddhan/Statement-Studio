import csv
import hashlib
import io
import json
import os
from datetime import date
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt
from .core import parse_csv, normalize, candidates, recurring, amount_paise, safe_csv
from .db import connection

ROOT = Path(__file__).resolve().parents[1]
Scope = Literal['personal', 'demo']

class CSVInput(BaseModel):
    text: str = Field(max_length=5*1024*1024)

class PreviewInput(CSVInput):
    mapping: dict[str, str]
    date_format: Literal['DMY','MDY','ISO'] = 'DMY'
    account: str = Field(min_length=1,max_length=80)

class ImportInput(PreviewInput):
    selected: list[StrictInt] = Field(max_length=5000)
    include_duplicates: bool = False
    filename: str = Field(max_length=200)
    request_id: str = Field(pattern=r'^[a-zA-Z0-9-]{8,80}$')

class LedgerInput(BaseModel):
    account: str = Field(min_length=1,max_length=80)
    date: str
    description: str = Field(min_length=1,max_length=240)
    amount: str
    kind: Literal['debit','credit']

class MatchInput(BaseModel):
    statement_id: StrictInt
    ledger_id: StrictInt


def seed_demo(db):
    if db.execute('SELECT count(*) FROM imports').fetchone()[0]:
        return
    year,month=date.today().year,date.today().month
    days=[]
    for offset in (2,1,0):
        index=year*12+month-1-offset
        days.append(f'{index//12:04}-{index%12+1:02}-01')
    db.execute("INSERT INTO imports(id,filename,account,result) VALUES ('demo','Fictional demo','Demo account','{}')")
    entries=[]
    for day in days:
        entries.extend([(day,'ACME PAYROLL',6500000,'credit'),(day,'STREAMBOX SUBSCRIPTION',49900,'debit')])
    entries.extend([(days[-1],'GROCERY MART',186550,'debit'),(days[-1],'METRO RECHARGE',100000,'debit'),(days[-1],'FREELANCE PAYMENT',850000,'credit')])
    for n,(day,description,amount,kind) in enumerate(entries):
        cur=db.execute('INSERT INTO statements(batch,row_number,account,date,description,amount,kind,fingerprint) VALUES (?,?,?,?,?,?,?,?)',('demo',n+2,'Demo account',day,description,amount,kind,f'demo-{n}'))
        if n in (0,2,4,6):
            db.execute('INSERT INTO ledger(account,date,description,amount,kind,statement_id) VALUES (?,?,?,?,?,?)',('Demo account',day,description,amount,kind,cur.lastrowid if n<4 else None))
    db.execute('INSERT INTO ledger(account,date,description,amount,kind) VALUES (?,?,?,?,?)',('Demo account',days[-1],'Coffee cash purchase',18000,'debit'))


def create_app(data_dir=None):
    app=FastAPI(title='Statement Studio',version='1.0.0')
    app.state.data_dir=data_dir or os.environ.get('STATEMENT_DB_DIR',str(ROOT/'data'))

    @app.middleware('http')
    async def local_access(request:Request, call_next):
        if request.url.hostname not in ('127.0.0.1','localhost'):
            return JSONResponse({'detail':'Local access only.'},status_code=403)
        origin=request.headers.get('origin')
        permitted={f'http://{request.headers.get("host")}', 'http://127.0.0.1:5174','http://localhost:5174'}
        if origin and origin not in permitted:
            return JSONResponse({'detail':'Origin not allowed.'},status_code=403)
        if request.method in ('POST','PUT'):
            chunks=[]; size=0
            async for chunk in request.stream():
                size+=len(chunk)
                if size>6*1024*1024:
                    return JSONResponse({'detail':'Request exceeds 6 MB.'},status_code=413)
                chunks.append(chunk)
            request._body=b''.join(chunks)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control']='no-store'
        return response

    @app.exception_handler(ValueError)
    async def bad_input(request,exc):
        return JSONResponse({'detail':str(exc)},status_code=400)

    @app.get('/api/state')
    def state(workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            if workspace=='demo': seed_demo(db)
            rows=[dict(r) for r in db.execute('SELECT s.*,l.id AS ledger_id FROM statements s LEFT JOIN ledger l ON l.statement_id=s.id ORDER BY s.date DESC,s.id DESC')]
            ledger=[dict(r) for r in db.execute('SELECT * FROM ledger ORDER BY date DESC,id DESC')]
            batches=[dict(r) for r in db.execute('SELECT id,filename,account,created FROM imports ORDER BY created DESC')]
        return {'statements':rows,'ledger':ledger,'imports':batches,'recurring':recurring(rows)}

    @app.post('/api/inspect')
    def inspect(body:CSVInput):
        headers,rows=parse_csv(body.text)
        aliases={'date':['date','transaction date','txn date','value date'], 'description':['description','narration','particulars','details'], 'debit':['debit','withdrawal','withdrawals','debit amount'], 'credit':['credit','deposit','deposits','credit amount']}
        mapping={k:next((h for h in headers if h.casefold() in names),'') for k,names in aliases.items()}
        return {'headers':headers,'sample':rows[:5],'row_count':len(rows),'mapping':mapping}

    @app.post('/api/preview')
    def preview(body:PreviewInput,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            existing=[r[0] for r in db.execute('SELECT fingerprint FROM statements')]
        return {'rows':normalize(body.text,body.mapping,body.date_format,body.account,existing)}

    @app.post('/api/import')
    def import_rows(body:ImportInput,workspace:Scope='personal'):
        digest=hashlib.sha256(json.dumps(body.model_dump(),sort_keys=True).encode()).hexdigest()
        with connection(app.state.data_dir,workspace) as db:
            db.execute('BEGIN IMMEDIATE')
            prior=db.execute('SELECT result FROM imports WHERE id=?',(body.request_id,)).fetchone()
            if prior:
                result=json.loads(prior[0])
                if result.get('digest')!=digest: raise HTTPException(409,'Import identifier was already used for different data.')
                return result
            existing=[r[0] for r in db.execute('SELECT fingerprint FROM statements')]
            rows=normalize(body.text,body.mapping,body.date_format,body.account,existing)
            chosen=set(body.selected)
            if not chosen: raise ValueError('Select at least one valid row.')
            by_number={r['row']:r for r in rows}
            if any(n not in by_number or not by_number[n]['valid'] for n in chosen):
                raise ValueError('Selection includes an invalid or missing row; nothing was imported.')
            db.execute('INSERT INTO imports(id,filename,account,result) VALUES (?,?,?,?)',(body.request_id,body.filename,body.account.strip(),'{}'))
            imported=0; skipped=0; seen=set(existing)
            for row in rows:
                if row['row'] not in chosen: continue
                if row['fingerprint'] in seen and not body.include_duplicates:
                    skipped+=1; continue
                db.execute('INSERT INTO statements(batch,row_number,account,date,description,amount,kind,fingerprint) VALUES (?,?,?,?,?,?,?,?)',(body.request_id,row['row'],row['account'],row['date'],row['description'],row['amount'],row['kind'],row['fingerprint']))
                seen.add(row['fingerprint']);imported+=1
            result={'imported':imported,'skipped_duplicates':skipped,'digest':digest}
            db.execute('UPDATE imports SET result=? WHERE id=?',(json.dumps(result),body.request_id))
        return result

    @app.delete('/api/imports/{batch_id}')
    def remove_import(batch_id:str,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            db.execute('DELETE FROM statements WHERE batch=?',(batch_id,))
            cur=db.execute('DELETE FROM imports WHERE id=?',(batch_id,))
            if cur.rowcount==0: raise HTTPException(404,'Import not found.')
        return {'ok':True}

    def ledger_values(body):
        try: day=date.fromisoformat(body.date)
        except ValueError: raise ValueError('Use a valid ISO calendar date.')
        if day.isoformat()!=body.date or day>date.today(): raise ValueError('Date must be valid and not in the future.')
        amount=amount_paise(body.amount)
        if not amount or not body.account.strip() or not body.description.strip(): raise ValueError('Account, description and a positive amount are required.')
        return (body.account.strip(),body.date,body.description.strip(),amount,body.kind)

    @app.post('/api/ledger')
    def add_ledger(body:LedgerInput,workspace:Scope='personal'):
        values=ledger_values(body)
        with connection(app.state.data_dir,workspace) as db:
            cur=db.execute('INSERT INTO ledger(account,date,description,amount,kind) VALUES (?,?,?,?,?)',values)
            return {'id':cur.lastrowid}

    @app.put('/api/ledger/{entry_id}')
    def edit_ledger(entry_id:int,body:LedgerInput,workspace:Scope='personal'):
        values=ledger_values(body)
        with connection(app.state.data_dir,workspace) as db:
            cur=db.execute('UPDATE ledger SET account=?,date=?,description=?,amount=?,kind=? WHERE id=? AND statement_id IS NULL',(*values,entry_id))
            if cur.rowcount!=1: raise HTTPException(409,'Entry is missing or matched. Unmatch it before editing.')
        return {'ok':True}

    @app.delete('/api/ledger/{entry_id}')
    def delete_ledger(entry_id:int,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            cur=db.execute('DELETE FROM ledger WHERE id=? AND statement_id IS NULL',(entry_id,))
            if cur.rowcount!=1: raise HTTPException(409,'Entry is missing or matched. Unmatch it before deleting.')
        return {'ok':True}

    @app.get('/api/candidates/{statement_id}')
    def get_candidates(statement_id:int,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            statement=db.execute('SELECT * FROM statements WHERE id=?',(statement_id,)).fetchone()
            if not statement: raise HTTPException(404,'Statement record not found.')
            return candidates(dict(statement),[dict(r) for r in db.execute('SELECT * FROM ledger WHERE statement_id IS NULL')])

    @app.post('/api/matches')
    def match(body:MatchInput,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            db.execute('BEGIN IMMEDIATE')
            statement=db.execute('SELECT * FROM statements WHERE id=?',(body.statement_id,)).fetchone()
            entry=db.execute('SELECT * FROM ledger WHERE id=?',(body.ledger_id,)).fetchone()
            if not statement or not entry or not candidates(dict(statement),[dict(entry)]):
                raise HTTPException(409,'Records changed or are incompatible. Refresh the suggestions.')
            if db.execute('SELECT id FROM ledger WHERE statement_id=?',(body.statement_id,)).fetchone():
                raise HTTPException(409,'Statement transaction is already matched.')
            db.execute('UPDATE ledger SET statement_id=? WHERE id=?',(body.statement_id,body.ledger_id))
        return {'ok':True}

    @app.delete('/api/matches/{statement_id}')
    def unmatch(statement_id:int,workspace:Scope='personal'):
        with connection(app.state.data_dir,workspace) as db:
            db.execute('UPDATE ledger SET statement_id=NULL WHERE statement_id=?',(statement_id,))
        return {'ok':True}

    @app.get('/api/report')
    def report(workspace:Scope='personal'):
        data=state(workspace);out=io.StringIO(newline='');writer=csv.writer(out)
        writer.writerow(['Source','ID','Account','Date','Description','Direction','Amount INR','Status','Matched ID'])
        for row in data['statements']:
            writer.writerow([safe_csv(v) for v in ['statement',row['id'],row['account'],row['date'],row['description'],row['kind'],f"{row['amount']/100:.2f}",'matched' if row['ledger_id'] else 'unmatched',row['ledger_id'] or '']])
        for row in data['ledger']:
            if row['statement_id'] is None:
                writer.writerow([safe_csv(v) for v in ['ledger',row['id'],row['account'],row['date'],row['description'],row['kind'],f"{row['amount']/100:.2f}",'unmatched','']])
        return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="reconciliation.csv"'})

    @app.get('/api/backup')
    def backup(workspace:Scope='personal'):
        return JSONResponse({'version':1,**state(workspace)},headers={'Content-Disposition':'attachment; filename="statement-studio-backup.json"'})

    @app.post('/api/demo/reset')
    def reset_demo():
        with connection(app.state.data_dir,'demo') as db:
            db.executescript('DELETE FROM ledger; DELETE FROM statements; DELETE FROM imports;')
            seed_demo(db)
        return {'ok':True}

    @app.get('/api/health')
    def health(): return {'status':'ok'}

    if (ROOT/'dist').is_dir():
        app.mount('/',StaticFiles(directory=ROOT/'dist',html=True),name='frontend')
    return app

app=create_app()
