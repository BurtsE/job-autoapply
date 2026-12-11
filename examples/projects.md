## Project details

### Payment events service
The company needed to react to payment events in real time, but the old system used slow batch jobs. I built a Go service that reads events from a queue and writes them to PostgreSQL. It handles 2,000 events per second, and the delay fell from minutes to under a second.

### Nightly import pipeline
Partners sent large files every night, and the old import was slow and fragile. I rewrote it in Python with small batches, retries and clear metrics. The import became six times faster, and the team now sees problems before customers do.
