from locust import HttpUser, TaskSet, task

from app.environment.host import get_host_for_locust_testing


class PokehubBehavior(TaskSet):
    def on_start(self):
        self.upload_page()

    @task
    def upload_page(self):
        response = self.client.get("/pokehub/upload")

        if response.status_code not in (200, 302):
            print(f"Pokehub upload page failed: {response.status_code}")


class PokehubUser(HttpUser):
    tasks = [PokehubBehavior]
    min_wait = 5000
    max_wait = 9000
    host = get_host_for_locust_testing()
