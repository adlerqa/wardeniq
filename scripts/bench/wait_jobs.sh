#!/bin/zsh
# Wait until every wardenIQ job id given has left the "running" state; print each job's final state.
#   zsh scripts/bench/wait_jobs.sh JOB_ID [JOB_ID ...]
bad=0
while true; do
  out=$(perl -e 'alarm 60; exec @ARGV' docker exec warden-app python -c "
import pymongo, os, sys
from bson import ObjectId
c=pymongo.MongoClient(os.environ.get('MONGO_URI') or os.environ['MONGO_URI_BUNDLED']); db=c[os.environ.get('DB_NAME','wardeniq')]
js=[db.jobs.find_one({'_id': ObjectId(i)}) for i in sys.argv[1:]]
print('RUNNING' if any(j and j['status'] in ('running','queued','pending') for j in js) else 'DONE')
for j in js: print(' ', str(j['_id'])[-4:], j['status'], j.get('stage'), round((j.get('updated_at',0)-j.get('created_at',0))/60,1),'min')
" "$@" 2>/dev/null)
  case "$out" in DONE*) echo "$out"; exit 0;; esac
  if [ -z "$out" ]; then bad=$((bad+1)); else bad=0; fi
  if [ $bad -ge 10 ]; then echo "DOCKER_UNRESPONSIVE: no answer from warden-app for 5 minutes"; exit 2; fi
  sleep 30
done
