import secrets

from django.db import migrations, models


def give_keys(apps, schema_editor):
    Cooker = apps.get_model("cooker", "Cooker")
    for c in Cooker.objects.filter(device_key=""):
        c.device_key = secrets.token_urlsafe(24)
        c.save(update_fields=["device_key"])


class Migration(migrations.Migration):

    dependencies = [("cooker", "0003_cooksession_quantity")]

    operations = [
        migrations.AddField(
            model_name="cooker",
            name="device_key",
            field=models.CharField(blank=True, default="", editable=False, max_length=64),
        ),
        migrations.RunPython(give_keys, migrations.RunPython.noop),
    ]
