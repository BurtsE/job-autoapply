#!/usr/bin/env bash
# Check which public ATS job board each company slug has.
for slug in "$@"; do
  greenhouse=$(curl -s -m 15 -o /dev/null -w '%{http_code}' "https://boards-api.greenhouse.io/v1/boards/$slug/jobs")
  lever=$(curl -s -m 15 "https://api.lever.co/v0/postings/$slug?mode=json" | head -c 1)
  ashby=$(curl -s -m 15 -o /dev/null -w '%{http_code}' "https://api.ashbyhq.com/posting-api/job-board/$slug")
  echo "$slug greenhouse=$greenhouse lever=$lever ashby=$ashby"
done
