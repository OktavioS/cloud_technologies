data "aws_rds_engine_version" "aurora_pg" {
  engine  = "aurora-postgresql"
  version = var.db_engine_major
  latest  = true
}

resource "aws_rds_cluster" "main" {
  cluster_identifier          = "${var.project}-db"
  engine                      = "aurora-postgresql"
  engine_mode                 = "provisioned"
  engine_version              = data.aws_rds_engine_version.aurora_pg.version_actual
  database_name               = var.db_name
  master_username             = "lab"
  manage_master_user_password = true
  enable_http_endpoint        = true
  db_subnet_group_name        = aws_db_subnet_group.main.name
  vpc_security_group_ids      = [aws_security_group.db.id]
  storage_encrypted           = true
  backup_retention_period     = 1
  skip_final_snapshot         = true
  deletion_protection         = false
  apply_immediately           = true

  serverlessv2_scaling_configuration {
    min_capacity             = var.db_min_acu
    max_capacity             = var.db_max_acu
    seconds_until_auto_pause = var.db_min_acu == 0 ? var.db_auto_pause_seconds : null
  }
}

resource "aws_rds_cluster_instance" "main" {
  identifier          = "${var.project}-db-1"
  cluster_identifier  = aws_rds_cluster.main.id
  instance_class      = "db.serverless"
  engine              = aws_rds_cluster.main.engine
  engine_version      = aws_rds_cluster.main.engine_version
  publicly_accessible = false
}

locals {
  db_secret_arn = aws_rds_cluster.main.master_user_secret[0].secret_arn

  db_env = {
    DB_CLUSTER_ARN = aws_rds_cluster.main.arn
    DB_SECRET_ARN  = local.db_secret_arn
    DB_NAME        = var.db_name
  }
}
