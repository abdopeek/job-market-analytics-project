from data_collectors.registry import get_collector
import database.db as db

compiled_jobs = [job.to_dict() for job in get_collector("cib").collect()]
db.insert_jobs(compiled_jobs)
print("Inserted into database, pipeline complete")
