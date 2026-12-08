from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("ops", "0051_drive")]

    operations = [
        migrations.AddField(model_name="site", name="order", field=models.IntegerField(default=0)),
        migrations.AddField(model_name="site", name="colour", field=models.CharField(blank=True, default="", max_length=7)),
        migrations.AddField(model_name="site", name="icon", field=models.CharField(blank=True, default="", max_length=300)),
        migrations.AlterModelOptions(name="site", options={"ordering": ["order", "name"]}),
    ]
