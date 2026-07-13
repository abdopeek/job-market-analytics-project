import data_collectors.cib_collector as cib
import database.db as db

compiled_jobs = cib.main()
# print(compiled_jobs)
db.insert_jobs(compiled_jobs)
print("Inserted into database, pipeline complete")
