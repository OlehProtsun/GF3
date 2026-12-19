"""Independent, synthetic EF transition evidence. No production config, mounts or services."""
import shutil
import sys
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from gfctl.core import migrations as m


def mid(i):
    return f"20300101{i:06d}_Synthetic{i:03d}"


def column(t, n, typ="TEXT", nullable=True):
    return {"kind":"AddColumnOperation","Table":t,"Name":n,"ColumnType":typ,"IsNullable":nullable,
            "annotations":{}, "DefaultValue":None, "DefaultValueSql":None, "ComputedColumnSql":None}


def delta(i):
    name = f"field_{i}"
    return {"id":mid(i),"operations":[column("parent",name)],
            "commands":[{"text":f'ALTER TABLE "parent" ADD "{name}" TEXT NULL;\n',"suppressTransaction":False}]}


def catalog(n):
    return {"format":m.FORMAT,"provider":m.PROVIDER,"providerVersion":"10.0.9.0","efVersion":"10.0.9.0",
            "nativeSqlite":"3.50.4","hasRuntimeSeed":False,"migrations":[delta(i) for i in range(1,n+1)]}


def initial(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''CREATE TABLE "__EFMigrationsHistory" ("MigrationId" TEXT PRIMARY KEY, "ProductVersion" TEXT NOT NULL);
        CREATE TABLE parent(id INTEGER PRIMARY KEY, note TEXT);
        CREATE TABLE duplicate_rows(value);
        INSERT INTO parent VALUES (1,'alpha'),(2,'beta');
        INSERT INTO duplicate_rows VALUES(NULL),(1),('1'),(1.0),(X'31'),(1),(1);''')
        db.commit()


def upgrade(path, first, last):
    # This fixture never uses the host-side DDL planner, including to produce SQL.
    with closing(sqlite3.connect(path)) as db:
        for i in range(first+1,last+1):
            db.execute(f'ALTER TABLE "parent" ADD "field_{i}" TEXT NULL')
            db.execute("INSERT INTO __EFMigrationsHistory VALUES(?,?)",(mid(i),"10.0.9"))
        db.commit()


def digest_path(path):
    with closing(sqlite3.connect(path)) as db:
        return m.schema_stamp(db)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.a=self.root/"before.db"
        self.b=self.root/"after.db"
        initial(self.a)

    def verify(self, start, end, **kwargs):
        options = dict(baseline_schema=digest_path(self.a),before_media={},after_media={},scratch_root=self.root)
        options.update(kwargs)
        return m.verify_rehearsal(catalog(start),catalog(end),self.a,self.b,**options)

    def pair(self, start, end):
        upgrade(self.a,0,start); shutil.copyfile(self.a,self.b); upgrade(self.b,start,end)

    def test_dynamic_chains_and_rerun(self):
        for start,end in ((90,91),(91,92),(89,92),(92,102),(102,152),(90,190),(90,90)):
            with self.subTest(start=start,end=end):
                with tempfile.TemporaryDirectory() as d:
                    self.a=Path(d)/"a"; self.b=Path(d)/"b"
                    initial(self.a); self.pair(start,end)
                    evidence=self.verify(start,end)
                    self.assertTrue(evidence["allowed"]); self.assertFalse(evidence["productionAuthorized"])
                    self.assertEqual(len(evidence["pending"]),end-start)
                    self.assertEqual(evidence["checkedRows"],9)
                    self.assertEqual(evidence["risk"], "N" if start==end else "A")
                    rerun=m.verify_rehearsal(catalog(end),catalog(end),self.b,self.b,
                       baseline_schema=digest_path(self.b),before_media={},after_media={})
                    self.assertEqual(rerun["risk"],"N")

    def test_partial_newer_or_rewritten_prior_blocks(self):
        self.pair(2,3)
        def plan(a,b,ids):
            return m.plan(a,b,ids,baseline_schema=digest_path(self.a),observed_schema=digest_path(self.a))
        self.assertEqual(plan(catalog(2),catalog(3),[mid(1),mid(3)])["risk"],"C")
        self.assertEqual(plan(catalog(2),catalog(1),[mid(1),mid(2)])["risk"],"C")
        candidate=catalog(3); candidate["migrations"][0]["commands"][0]["text"]+=" "
        self.assertEqual(plan(catalog(2),candidate,[mid(1),mid(2)])["risk"],"C")
        with self.assertRaises(m.Blocked):
            self.verify(2,4)
        with self.assertRaises(m.Blocked):
            self.verify(2,3,baseline_schema="0"*64)

    def test_same_history_but_schema_seed_or_old_values_changed(self):
        self.pair(2,3)
        statements=[
            "CREATE VIEW extra AS SELECT 1",
            "CREATE TRIGGER unexpected AFTER INSERT ON parent BEGIN SELECT 1; END",
            "UPDATE duplicate_rows SET value='1' WHERE typeof(value)='integer' AND rowid=2",
            "DELETE FROM duplicate_rows WHERE rowid=7",
            "UPDATE parent SET field_3='backfill' WHERE id=2",
            "UPDATE __EFMigrationsHistory SET ProductVersion='other' WHERE MigrationId='"+mid(1)+"'",
        ]
        for sql in statements:
            with self.subTest(sql=sql):
                shutil.copyfile(self.a,self.b); upgrade(self.b,2,3)
                with closing(sqlite3.connect(self.b)) as db: db.execute(sql); db.commit()
                with self.assertRaises(m.Blocked):
                    self.verify(2,3)

    def test_nontransactional_rebuild_seed_opaque_and_new_default_do_not_qualify(self):
        self.pair(1,2)
        def test(change,expected):
            candidate=catalog(2); change(candidate,candidate["migrations"][1],candidate["migrations"][1]["operations"][0])
            r=m.plan(catalog(1),candidate,[mid(1)],baseline_schema=digest_path(self.a),observed_schema=digest_path(self.a))
            self.assertEqual(r["risk"],expected);self.assertFalse(r["allowed"])
        for typ in ("DropTableOperation","DropColumnOperation","DropIndexOperation","DropForeignKeyOperation","SqlOperation","MysteryOperation"):
            test(lambda c,x,o:o.update(kind=typ),"C")
        for typ in ("AlterColumnOperation","RenameColumnOperation","AddForeignKeyOperation","InsertDataOperation","UpdateDataOperation"):
            test(lambda c,x,o:o.update(kind=typ),"B")
        test(lambda c,x,o:o.update(IsNullable=False),"B")
        test(lambda c,x,o:o.update(DefaultValue="preset"),"B")
        test(lambda c,x,o:o.update(kind="CreateIndexOperation",IsUnique=True,Columns=["note"]),"B")
        test(lambda c,x,o:x["commands"][0].update(suppressTransaction=True),"B")
        test(lambda c,x,o:x["commands"][0].update(text="SELECT 1;"),"C")
        test(lambda c,x,o:c.update(hasRuntimeSeed=True),"C")
        test(lambda c,x,o:c.update(providerVersion="99.0"),"C")

    def test_real_index_and_child_constraints(self):
        self.pair(1,1)
        a=catalog(1); b=catalog(1); table="child"
        op={"kind":"CreateTableOperation","Name":table,"Columns":[column(table,"id","INTEGER",False),column(table,"label","TEXT",False)],
            "PrimaryKey":{"Name":"PK_child","Columns":["id"]},"ForeignKeys":[{"kind":"AddForeignKeyOperation","Name":"FK_child",
            "Table":table,"Columns":["id"],"PrincipalTable":"parent","PrincipalColumns":["id"],"OnDelete":"Cascade","OnUpdate":"NoAction"}]}
        ddl='CREATE TABLE "child" (\n    "id" INTEGER NOT NULL CONSTRAINT "PK_child" PRIMARY KEY,\n    "label" TEXT NOT NULL,\n    CONSTRAINT "FK_child" FOREIGN KEY ("id") REFERENCES "parent" ("id") ON DELETE CASCADE\n);'
        index={"kind":"CreateIndexOperation","Table":"child","Name":"IX_child_label","Columns":["label"],"IsUnique":False}
        sql='CREATE INDEX "IX_child_label" ON "child" ("label");'
        b["migrations"] += [{"id":mid(2),"operations":[op,index],
            "commands":[{"text":ddl,"suppressTransaction":False},{"text":sql,"suppressTransaction":False}]}]
        with closing(sqlite3.connect(self.b)) as db:
            db.execute(ddl); db.execute(sql); db.execute('INSERT INTO __EFMigrationsHistory VALUES(?,?)',(mid(2),"10.0.9")); db.commit()
        kwargs=dict(baseline_schema=digest_path(self.a),before_media={},after_media={})
        self.assertEqual(m.verify_rehearsal(a,b,self.a,self.b,**kwargs)["fkProbes"],1)
        op["ForeignKeys"][0]["PrincipalColumns"]=["note"]
        b["migrations"][-1]["commands"][0]["text"]=ddl.replace('"parent" ("id")','"parent" ("note")')
        with self.assertRaises(m.Blocked):
            m.verify_rehearsal(a,b,self.a,self.b,**kwargs)

    def test_lock_never_auto_clears_and_incomplete_file_proof_blocks(self):
        self.pair(1,1)
        for media in ({"a.gif":"b"*64},None):
            with self.assertRaises(m.Blocked): self.verify(1,1,after_media=media)
        with closing(sqlite3.connect(self.a)) as db:
            db.executescript('CREATE TABLE "__EFMigrationsLock"(Id INTEGER NOT NULL PRIMARY KEY,Timestamp TEXT NOT NULL); INSERT INTO __EFMigrationsLock VALUES(1,"fixture");')
            self.assertEqual(m.doctor_lock(db,"active")["state"],"active-runner")
            self.assertEqual(m.doctor_lock(db,"confirmed-absent")["state"],"possibly-abandoned")
            self.assertEqual(m.doctor_lock(db)["state"],"unknown")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM __EFMigrationsLock").fetchone()[0],1)
        with self.assertRaises(m.Blocked): self.verify(1,1)

    def test_enrollment_cannot_accept_disagreeing_readings_or_small_quota(self):
        self.pair(1,1); schema=digest_path(self.a)
        self.assertEqual(m.enroll_baseline(catalog(1),catalog(1),schema,schema)["schema"],schema)
        with self.assertRaises(m.Blocked): m.enroll_baseline(catalog(1),catalog(2),schema,schema)
        with self.assertRaises(m.Blocked): self.verify(1,1,quota_bytes=4096)

    def test_receipt_requires_every_previous_identity_and_wire_contract_matches_artifact(self):
        self.pair(2,3)
        base=catalog(2); cand=catalog(3)
        receipt={"format":"gfctl-historical-lab/v1","normalization":m.CATALOG,
                 "metadata":{k:v for k,v in base.items() if k!="migrations"},
                 "identities":[[r["id"],m._hash(r)] for r in base["migrations"]]}
        self.assertEqual(m.pinned_prefix(cand,receipt),base)
        wire=m.as_contract(base,cand,self.verify(2,3))
        self.assertEqual(wire["kind"],"MigrationPlan");self.assertFalse(wire["evidence"]["productionAuthorized"])
        cand["migrations"][1]["operations"][0]["Name"]="different"
        with self.assertRaises(m.Blocked): m.pinned_prefix(cand,receipt)
        with self.assertRaises(m.Blocked): m.as_contract(base,cand,self.verify(2,3))

    def test_time_and_output_quota_are_enforced_before_parsing(self):
        from lab.bounded_evidence import read_process_json
        def call(script,**kwargs): return read_process_json([sys.executable,"-c",script],**kwargs)
        self.assertEqual(call('print("[1]")'),[1])
        with self.assertRaises(ValueError): call("print('x'*120)",max_bytes=32)
        with self.assertRaises(ValueError): call("import time; time.sleep(2)",timeout=.2)
        with self.assertRaises(ValueError): call("print('NaN')")
        with self.assertRaises(ValueError): call("""print('{"a":1,"a":2}')""")

    def test_unknown_lock_or_real_disk_quota_fails_closed(self):
        self.pair(1,1)
        with closing(sqlite3.connect(self.a)) as db:
            db.execute("CREATE TABLE __EFMigrationsLock(Id,T TEXT)")
            self.assertTrue(m.doctor_lock(db)["blocking"])
            self.assertEqual(m.doctor_lock(db)["state"],"unknown")
            db.execute("DROP TABLE __EFMigrationsLock")
            db.execute("INSERT INTO duplicate_rows VALUES(zeroblob(100000))")
            db.commit()
        with self.assertRaisesRegex(m.Blocked,"quota"): self.verify(1,1,quota_bytes=65536)

    def test_normalization_is_portable_and_does_not_erase_literal_content(self):
        sql="CREATE TABLE x ("+chr(13)+chr(10)+"v TEXT DEFAULT 'x"+chr(13)+chr(10)+"y')"
        self.assertEqual(m._ddl_newlines(sql),"CREATE TABLE x ("+chr(10)+"v TEXT DEFAULT 'x"+chr(13)+chr(10)+"y')")
