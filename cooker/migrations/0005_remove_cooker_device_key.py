from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("cooker", "0004_cooker_device_key")]

    operations = [
        migrations.RemoveField(model_name="cooker", name="device_key"),
    ]
