from django.db import migrations, models


class Migration(migrations.Migration):
    """The record of a post to X that has no row of its own (the Monday
    "what moved the JMI" post, core/social/index_post.py). A new table only:
    code that does not know it is unaffected, so it can go before or after
    the workers restart."""

    dependencies = [
        ('core', '0160_company_files_exchange_forms'),
    ]

    operations = [
        migrations.CreateModel(
            name='XPost',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(max_length=30)),
                ('key', models.CharField(max_length=40)),
                ('text', models.TextField(blank=True, default='')),
                ('x_post_id', models.CharField(blank=True, default='', max_length=40)),
                ('posted_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'db_table': 'x_posts',
                'unique_together': {('kind', 'key')},
            },
        ),
    ]
