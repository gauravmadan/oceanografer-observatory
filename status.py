from common import conn,DB
print('Local database:',DB)
with conn() as c:
    print('\nFEED STATUS')
    for feed,attempt,success,ok,detail in c.execute('SELECT * FROM update_status ORDER BY feed'):
        print(f'{"OK" if ok else "FAILED"} {feed}: {detail} | attempted {attempt} | last success {success}')
    print('\nARCHIVE COVERAGE')
    for s,n,first,last in c.execute('SELECT series,count(*),min(observed_at),max(observed_at) FROM observation GROUP BY series ORDER BY series'):
        print(f'{s:38s} {n:>7} {first[:10]} through {last[:10]}')
